"""peer_coordination.py — cross-instance file-conflict coordination.

Multiple laintas_cli processes on the same machine, started in the same
working directory, are completely unaware of each other.  That allows two
silent failure modes:

  1. Stale read: instance B read file X earlier; instance A rewrites X;
     B's in-context snapshot of X is now wrong and B keeps editing based
     on it.
  2. Lost update: A and B both fs.write X; whichever lands last silently
     discards the other's change.

This module adds a lazy, file-system based coordination layer:

  L0 registry      — every instance registers
                     ~/.laintas/instances/<cwd_hash>/<id>.json and refreshes
                     its mtime as a heartbeat; peers discover each other by
                     scanning that directory.
  L1 fingerprints  — fs.read records a per-file etag; fs.write / fs.edit
                     verify the etag still matches before landing (CAS) and
                     refuse loudly otherwise.  fs.read reports when a file
                     changed since the instance last read it.
  L2 write log     — successful writes are appended to a per-day jsonl so a
                     change can be attributed to the instance that made it.

File accesses always share a per-path process lock, so a read and its recorded
fingerprint describe the same version. Fingerprint tracking, the write log and the conflict checks
activate only after a second live peer is detected (or an explicit
`peer_coordination: off` runtime config forces them off).
"""

from __future__ import annotations

import errno
import hashlib
import json
import os
import re
import stat
import threading
import time
import uuid
from collections import OrderedDict
from contextlib import ExitStack, contextmanager
from pathlib import Path
from typing import Optional

import paths
import file_lock

# Tuneables
_HEARTBEAT_STALE_SECS = 600      # a registration file this old is dead (10 min)
_INSTANCE_SCAN_INTERVAL = 5.0    # min seconds between registry rescans
_HEARTBEAT_INTERVAL = 15.0       # min seconds between own mtime refreshes
_FP_CACHE_LIMIT = 2000           # LRU cap on tracked read fingerprints
_WRITES_RETENTION_DAYS = 3
_WRITE_ENTRY_MAX_BYTES = 65536   # cap a single log line
_ETAG_CONTENT_CAP = 262144       # files ≤256KB get a content hash in their etag
_SHELL_CHANGE_LIMIT = 40         # max files one post-shell scan reports
_FILE_LOCK_SLOTS = 1024         # bound persistent sidecars across all accessed paths


@contextmanager
def write_guard(*filenames, shared=False):
    """Serialize cooperating writers from their first read through commit.

    Locks live in the shared instance directory, outside the files being
    replaced. Stable hash slots bound metadata growth; collisions only
    serialize unrelated accesses. Resolve aliases and sort lock paths to give
    multi-path moves the same order. Sidecars must never be unlinked.

    With ``shared=True`` the underlying file locks are taken shared
    (``LOCK_SH``) instead of exclusive: cooperating readers can hold them
    at the same time, while an exclusive holder still excludes everyone.
    """
    lock_dir = paths.INSTANCES_DIR / "file-locks"
    locks = {
        lock_dir / f"{int(hashlib.sha256(os.fsencode(os.path.realpath(name))).hexdigest(), 16) % _FILE_LOCK_SLOTS:04x}.lock"
        for name in filenames
    }
    with ExitStack() as stack:
        for lock in sorted(locks):
            stack.enter_context(file_lock.guard(
                lock, rank=file_lock.WORKSPACE, shared=shared))
        yield


def write_bytes_atomically(filename, data: bytes) -> None:
    """Commit complete file contents while preserving mode and symlink targets.

    The caller holds write_guard through its read/check/write operation.
    Atomic replacement alone does not protect against a stale snapshot.
    """
    target = Path(os.path.realpath(filename))
    # A valid target basename can already consume NAME_MAX bytes.
    tmp = target.with_name(f".laintas-write-{uuid.uuid4().hex}.tmp")
    try:
        try:
            mode = stat.S_IMODE(target.stat().st_mode)
        except FileNotFoundError:
            mode = None
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o666)
        with os.fdopen(fd, "wb") as stream:
            stream.write(data)
            stream.flush()
            if mode is not None:
                os.fchmod(stream.fileno(), mode)
            os.fsync(stream.fileno())
        os.replace(tmp, target)
    finally:
        tmp.unlink(missing_ok=True)


def _stat_triple(abs_path: str):
    """Cheap file identity for the post-shell scan; None once the path is gone.

    A scan that recomputed ``file_etag`` for every tracked file would read and
    hash up to 2000 files after each mutating command. lstat answers "could
    this have changed?" for ~1µs, and the content hash is then only paid for
    the handful whose size or mtime actually moved.
    """
    try:
        st = os.lstat(abs_path)
    except OSError:
        return None
    return (st.st_ino, st.st_size, st.st_mtime_ns)


def _cwd_hash(cwd: str) -> str:
    return hashlib.sha256(os.path.realpath(cwd).encode()).hexdigest()[:16]


def file_etag(abs_path: str) -> str:
    """File identity: stat fields (dev/ino/mode/size/mtime_ns) + content hash.

    Content is included (up to a size cap) so same-size writes that land
    within the filesystem's timestamp granularity are still detected — the
    test env showed mtime_ns identical for two consecutive same-size writes.
    Files larger than the cap rely on stat alone (documented limitation).
    Empty string when the path cannot be stat'ed (e.g. does not exist yet).
    """
    try:
        st = os.lstat(abs_path)
    except OSError:
        return ""
    digest = hashlib.sha256()
    digest.update(
        f"{st.st_dev}\0{st.st_ino}\0{st.st_mode}\0{st.st_size}\0"
        f"{st.st_mtime_ns}\0".encode("utf-8", errors="surrogateescape"))
    if stat.S_ISREG(st.st_mode) and st.st_size <= _ETAG_CONTENT_CAP:
        try:
            with open(abs_path, "rb") as f:
                digest.update(f.read())
        except OSError:
            pass
    return digest.hexdigest()


class _PeerCoordinator:
    def __init__(self) -> None:
        self._enabled = False
        self._instance_id = paths.PROCESS_INSTANCE_ID
        self._cwd_hash = ""
        self._reg_file: Optional[Path] = None
        self._read_fps: dict[str, str] = {}    # (actor, realpath) -> etag
        # LRU order of those keys; OrderedDict so evicting the oldest key
        # is O(1) (popitem(last=False)) instead of a list pop(0).
        self._fp_order: OrderedDict = OrderedDict()
        # key -> (ino, size, mtime_ns) at fingerprint time. Lets a post-shell
        # scan skip the content hash for tracked files nothing touched.
        self._read_stats: dict[str, tuple] = {}
        self._last_scan = 0.0
        self._last_heartbeat = 0.0
        # Writers sharing this process's working directory that are NOT this
        # process's agent loop — today that means an attached Helpwow, reaching
        # the disk through the P2P filesystem RPC or the local bridge.
        #
        # Without this, two AIs editing one repo through one CLI were invisible
        # to each other: the peer scan counts processes, and Helpwow's writes
        # land inside this one. A frontend agent and a backend agent would then
        # silently overwrite each other's edits with no error on either side,
        # which is exactly the case this module exists to prevent.
        self._lock = threading.RLock()
        self._actors: set = set()

    # ── lifecycle ────────────────────────────────────────────────────
    def register(self, cwd: str) -> None:
        """Register this instance (called once at process startup)."""
        self._cwd_hash = _cwd_hash(cwd)
        self._reg_cwd = cwd
        payload = {
            "instance_id": self._instance_id,
            "pid": os.getpid(),
            "cwd": cwd,
            "started_at": time.time(),
        }
        reg_dir = paths.INSTANCES_DIR / self._cwd_hash
        # Two attempts: gc_stale_state in another process may remove an empty,
        # day-old directory between our mkdir and our write.
        for attempt in (1, 2):
            try:
                reg_dir.mkdir(parents=True, exist_ok=True)
                try:
                    os.chmod(reg_dir, 0o700)
                except OSError:
                    pass
                tmp = reg_dir / f".{self._instance_id}.tmp"
                dest = reg_dir / f"{self._instance_id}.json"
                tmp.write_text(json.dumps(payload), encoding="utf-8")
                os.replace(str(tmp), str(dest))
                self._reg_file = dest
                return
            except FileNotFoundError:
                if attempt == 2:
                    self._reg_file = None
            except OSError:
                self._reg_file = None   # best-effort: coordination silently off
                return

    def attach_actor(self, actor: str) -> None:
        """Declare a second writer inside this process (e.g. an attached Helpwow).

        Coordination activates immediately: unlike a peer process, an actor is
        known the moment it connects, so there is nothing to discover by
        scanning and no reason to wait for the next turn's rescan.
        """
        if not actor or actor == self._instance_id:
            return
        with self._lock:
            self._actors.add(actor)
            if not _explicitly_off():
                self._enabled = True

    def detach_actor(self, actor: str) -> None:
        """That writer went away; drop what it had read."""
        with self._lock:
            self._actors.discard(actor)
            self._forget_actor(actor)
            if not self._actors and len(self._active_peers()) < 2:
                self._enabled = False
                self._read_fps.clear()
                self._fp_order.clear()
                self._read_stats.clear()

    def _forget_actor(self, actor: str) -> None:
        prefix = f"{actor}\0"
        stale = [k for k in self._read_fps if k.startswith(prefix)]
        for key in stale:
            self._read_fps.pop(key, None)
            self._read_stats.pop(key, None)
            self._fp_order.pop(key, None)

    def unregister(self) -> None:
        """Remove this instance's registration (process exit)."""
        if self._reg_file is not None:
            try:
                self._reg_file.unlink(missing_ok=True)
            except OSError:
                pass
            self._reg_file = None

    # ── activation / deactivation ────────────────────────────────────
    def maybe_update(self) -> bool:
        """Re-scan peer registrations; returns whether coordination is active.

        Called once per agent turn.  Also refreshes this instance's own
        heartbeat so a busy instance stays visible to peers.
        """
        if _explicitly_off():
            if self._enabled:
                self._enabled = False
                self._read_fps.clear()
                self._fp_order.clear()
                self._read_stats.clear()
            return False
        self._heartbeat()
        now = time.monotonic()
        if now - self._last_scan < _INSTANCE_SCAN_INTERVAL:
            return self._enabled
        self._last_scan = now
        want = len(self._active_peers()) >= 2 or bool(self._actors)
        if want != self._enabled:
            self._enabled = want
            if not want:
                self._read_fps.clear()
                self._fp_order.clear()
                self._read_stats.clear()
        return self._enabled

    def enabled(self) -> bool:
        """Cheap in-memory check used on hot paths (fs.read / fs.write)."""
        return self._enabled

    # ── registry scan ────────────────────────────────────────────────
    def _active_peers(self) -> list[str]:
        """Instance ids whose registration files are fresh (not stale)."""
        if not self._cwd_hash:
            return []
        reg_dir = paths.INSTANCES_DIR / self._cwd_hash
        try:
            entries = list(reg_dir.glob("*.json"))
        except OSError:
            return []
        now = time.time()
        active = []
        for p in entries:
            try:
                if now - p.stat().st_mtime > _HEARTBEAT_STALE_SECS:
                    continue
            except OSError:
                continue
            active.append(p.stem)
        return active

    def _heartbeat(self) -> None:
        if self._reg_file is None:
            return
        now = time.time()
        if now - self._last_heartbeat < _HEARTBEAT_INTERVAL:
            return
        self._last_heartbeat = now
        try:
            os.utime(self._reg_file, None)
        except FileNotFoundError:
            # gc_stale_state collected it (or someone cleaned the directory):
            # this instance is alive, so put itself back.
            cwd = getattr(self, "_reg_cwd", None)
            if cwd:
                self.register(cwd)
        except OSError:
            pass

    # ── L1: read fingerprints (CAS) ──────────────────────────────────
    def _key(self, actor: Optional[str], real: str) -> str:
        return f"{actor or self._instance_id}\0{real}"

    def note_read(self, abs_path: str, actor: Optional[str] = None) -> dict:
        if not self._enabled:
            return {"changed": False, "prev": ""}
        real = os.path.realpath(abs_path)
        cur = file_etag(real)
        key = self._key(actor, real)
        with self._lock:
            prev = self._read_fps.get(key, "")
            self._set_fp(key, cur)
        return {"changed": bool(prev) and prev != cur, "prev": prev}

    def note_write(self, abs_path: str, actor: Optional[str] = None) -> str:
        if not self._enabled:
            return ""
        real = os.path.realpath(abs_path)
        etag = file_etag(real)
        with self._lock:
            self._set_fp(self._key(actor, real), etag)
        return etag

    def assert_unchanged(self, abs_path: str, actor: Optional[str] = None) -> Optional[str]:
        if not self._enabled:
            return None
        real = os.path.realpath(abs_path)
        with self._lock:
            prev = self._read_fps.get(self._key(actor, real), "")
        if not prev:
            return None          # never read it — nothing to protect
        if prev != file_etag(real):
            return ("file changed since it was last read here "
                    "(another instance, process or attached client modified "
                    "it) — re-read and retry")
        return None

    def note_shell_change(self, command: str,
                          limit: int = _SHELL_CHANGE_LIMIT) -> list[str]:
        """Report tracked files a shell command in THIS process just changed.

        ``git checkout -- .``, ``git apply -R``, ``sed -i`` and friends rewrite
        the workspace without going through fs.write, so nothing here would
        otherwise notice: the agent keeps editing against a snapshot that is no
        longer on disk, and the write log cannot attribute the change to
        anyone. The tracked fingerprint set is the watch list — a file nobody
        read has no in-context copy to go stale, so scanning it is both
        sufficient and far cheaper than walking the repo.

        Changed files are logged for attribution but deliberately NOT
        re-fingerprinted. Refreshing here would let the next fs.edit land on
        the stale snapshot, which is the lost update this module exists to
        prevent; the fingerprint moves when the agent actually re-reads.
        """
        if not self._enabled:
            return []
        prefix = f"{self._instance_id}\0"
        changed: list[str] = []
        for key, prev in list(self._read_fps.items()):
            if not key.startswith(prefix):
                continue                      # another actor's view, not ours
            real = key[len(prefix):]
            cur_stat = _stat_triple(real)
            if cur_stat == self._read_stats.get(key):
                continue                      # untouched: skip the content hash
            cur = file_etag(real)
            # Record the stat we just paid for. That is what makes a report
            # once-per-change rather than once-per-command: the fingerprint
            # stays stale on purpose (so the write-side CAS still refuses the
            # edit), but the scan will not re-announce the same content on
            # every subsequent shell call until the agent re-reads.
            self._read_stats[key] = cur_stat
            if prev == cur:
                continue                      # same bytes (a formatter no-op)
            changed.append(real)
            self.log_write(real, f"shell:{command[:60]}", etag=cur)
            if len(changed) >= limit:
                break
        return changed

    def _set_fp(self, key: str, etag: str) -> None:
        if key not in self._read_fps:
            self._fp_order[key] = None
            if len(self._fp_order) > _FP_CACHE_LIMIT:
                old, _ = self._fp_order.popitem(last=False)
                self._read_fps.pop(old, None)
                self._read_stats.pop(old, None)
        self._read_fps[key] = etag
        _real = key.split("\0", 1)[1] if "\0" in key else ""
        self._read_stats[key] = _stat_triple(_real)

    # ── L2: write log ────────────────────────────────────────────────
    def log_write(self, abs_path: str, op: str, actor: Optional[str] = None,
                  etag: Optional[str] = None) -> None:
        """Append one write event to the per-day log (attribution only).

        ``etag`` may carry the fingerprint the caller already computed for
        this write (see note_write); when omitted it is computed here.
        """
        if not self._enabled:
            return
        try:
            day = time.strftime("%Y%m%d")
            log_dir = paths.WRITES_DIR / self._cwd_hash
            log_dir.mkdir(parents=True, exist_ok=True)
            try:
                os.chmod(log_dir, 0o700)
            except OSError:
                pass
            entry = {
                "t": time.time(),
                "instance_id": self._instance_id,
                "actor": actor or self._instance_id,
                "pid": os.getpid(),
                "path": abs_path,
                "etag": file_etag(abs_path) if etag is None else etag,
                "op": op,
            }
            line = json.dumps(entry, ensure_ascii=False, separators=(",", ":"))
            if len(line) > _WRITE_ENTRY_MAX_BYTES:
                return
            with open(log_dir / f"{day}.jsonl", "a", encoding="utf-8") as f:
                f.write(line + "\n")
            _gc_writes(log_dir)
        except OSError:
            pass


_coord: Optional[_PeerCoordinator] = None

# Session leases this process currently owns: {(cwd_hash, session_id), ...}.
# Tracked so release_all_leases() can clean up on process exit.
_held_leases: set = set()


def get_coord() -> _PeerCoordinator:
    global _coord
    if _coord is None:
        _coord = _PeerCoordinator()
    return _coord


# ── explicit override (`peer_coordination: off` runtime config) ────────
_OFF_OVERRIDE: Optional[bool] = None


def _explicitly_off() -> bool:
    """True when the user forced coordination off via runtime config.

    Read lazily and cached so the hot paths never pay for an import.
    """
    global _OFF_OVERRIDE
    if _OFF_OVERRIDE is None:
        try:
            from agent_loop import get_runtime_config
            _OFF_OVERRIDE = (get_runtime_config("peer_coordination") == "off")
        except Exception:
            _OFF_OVERRIDE = False
    return _OFF_OVERRIDE


# Last _gc_writes run per log directory: (calendar day, entry-name set).
# The retention window is measured in days, so re-scanning the directory on
# every logged write buys nothing. The scan is skipped while the calendar
# day is unchanged AND the set of *.jsonl names is identical: appends to an
# existing day file do not change the name set, so the steady-state write
# path pays one listdir instead of a glob+stat pass. A stale day file
# dropped into (or removed from) the directory changes the name set and
# re-arms the scan, so it is still pruned by the next write. Directory
# mtime cannot serve as the change signal here: its granularity on some
# filesystems is ~1ms, so a drop landing in the same tick as the previous
# write was recorded under the old mtime and the scan never re-ran.
_gc_writes_state: dict[str, tuple] = {}


def _gc_names(log_dir: Path) -> tuple | None:
    """Sorted *.jsonl entry names in *log_dir*; None when unreadable."""
    try:
        return tuple(sorted(
            name for name in os.listdir(log_dir) if name.endswith(".jsonl")))
    except OSError:
        return None


def _gc_writes(log_dir: Path) -> None:
    """Drop write-log days older than the retention window.

    Keyed on the YYYYMMDD filename prefix, not mtime: appending to today's
    file refreshes its mtime, which would make an mtime-based check keep
    stale files forever.
    """
    today = time.strftime("%Y%m%d")
    key = str(log_dir)
    names = _gc_names(log_dir)
    if names is not None and _gc_writes_state.get(key) == (today, names):
        return
    try:
        cutoff = time.strftime(
            "%Y%m%d",
            time.localtime(time.time() - _WRITES_RETENTION_DAYS * 86400))
        for p in log_dir.glob("*.jsonl"):
            name = p.stem
            if len(name) == 8 and name.isdigit() and name < cutoff:
                p.unlink(missing_ok=True)
    except OSError:
        pass
    # Record the post-scan name set: a pruning unlink changes it again, and
    # recording the pre-scan set would re-run the scan on the next write
    # for no reason.
    names = _gc_names(log_dir)
    if names is not None:
        _gc_writes_state[key] = (today, names)


# ── Session Lease (single-owner for resumed sessions) ──────────────────
#
# A resumed session must not be held by two live instances at once — both
# would write the same <cwd_hash>_session_<id>.json and last-writer-wins
# would silently drop one side's progress.  We solve this at the source by
# giving each logical session a single-owner lease (a lock file recording
# the owning pid), checked *before* a /resume is allowed to take over.
#
# Stale-lock recovery uses pid liveness (os.kill(pid, 0)) rather than a
# timeout: an active instance may legitimately go long stretches without
# writing, so mtime would wrongly declare it dead.  This mirrors the
# pidlock / OpenClaw approach to stale session locks.

# A lease is only meaningful when another instance might contend for the
# session.  Single-instance runs still create the lease (cheap, one atomic
# write) so that a second instance starting later sees it; the check itself
# is what stays lazy.


#: A per-cwd lock/registry directory this long untouched and empty is litter.
_STATE_DIR_MAX_AGE = 86400
#: A registration older than this goes even when its pid is alive: pids get
#: reused, and a live instance heartbeats well inside it (and re-registers if
#: its file went missing anyway).
_REGISTRATION_MAX_AGE = 7 * 86400


def gc_stale_state(now: Optional[float] = None) -> dict:
    """Remove what dead instances left in ``instances/`` and ``session_locks/``.

    Nothing reclaimed these: a killed process never runs its atexit
    unregister, a released lease leaves its per-cwd directory behind, and a
    test run in a temp directory leaves a directory per temp path. One working
    machine had 2,527 registry directories and 2,875 empty lock directories.

    Removes only
      * registration files whose pid is dead (and that are past the heartbeat
        staleness window), or that are older than a week;
      * lease files whose owner pid is dead;
      * directories that are then empty and untouched for a day.
    Best-effort, never raises. Returns counts for diagnostics.
    """
    now = time.time() if now is None else now
    removed = {"registrations": 0, "leases": 0, "dirs": 0}

    def _age(p: Path) -> float:
        return now - p.stat().st_mtime

    def _owner_pid(p: Path) -> int:
        try:
            return int(json.loads(p.read_text(encoding="utf-8")).get("pid") or 0)
        except (OSError, ValueError, TypeError, AttributeError):
            return 0

    for root, suffix, is_stale in (
            (paths.INSTANCES_DIR, ".json",
             lambda p: _age(p) > _REGISTRATION_MAX_AGE or (
                 _age(p) > _HEARTBEAT_STALE_SECS and not _pid_alive(_owner_pid(p)))),
            (paths.SESSION_LOCKS_DIR, ".lock",
             lambda p: _age(p) > _HEARTBEAT_STALE_SECS
             and not _pid_alive(_owner_pid(p)))):
        try:
            subdirs = [d for d in root.iterdir() if d.is_dir() and not d.is_symlink()]
        except OSError:
            continue
        for sub in subdirs:
            try:
                # Judged by its age before we delete from it (that bumps it).
                dir_age = _age(sub)
                for f in sub.iterdir():
                    if f.name.endswith(suffix) and f.is_file() and is_stale(f):
                        if suffix == ".lock":
                            import file_lock
                            with file_lock.guard(paths.SESSION_LOCKS_DIR / f".{sub.name}.claim", rank=file_lock.CLAIM):
                                if not f.exists() or not is_stale(f):
                                    continue
                                f.unlink(missing_ok=True)
                        else:
                            f.unlink(missing_ok=True)
                        key = "registrations" if suffix == ".json" else "leases"
                        removed[key] += 1
                if dir_age > _STATE_DIR_MAX_AGE:
                    sub.rmdir()      # fails, harmlessly, unless empty
                    removed["dirs"] += 1
            except OSError:
                continue
    return removed


def _pid_alive(pid: int) -> bool:
    """POSIX liveness probe: True if a process with this pid exists."""
    if not pid or pid <= 0:
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True   # exists, owned by another user
    except OSError:
        return False
    return True


def acquire_session_lease(cwd: str, session_id: str) -> dict:
    """Try to take ownership of a logical session for this instance.

    Returns {"ok": True, "owner": None} on success (lease created or this
    instance already owns it), or {"ok": False, "owner": {...}} when another
    *live* instance currently owns the session.  A stale lease (owner pid
    dead) is broken and taken over automatically.
    """
    try:
        import file_lock
        # Serialize stale-owner replacement too; an atomic rename alone lets
        # two contenders both replace a dead lease and both report success.
        for attempt in range(2):
            try:
                with file_lock.guard(paths.SESSION_LOCKS_DIR / f".{_cwd_hash(cwd)}.claim", rank=file_lock.CLAIM):
                    return _acquire_session_lease(cwd, session_id)
            except FileNotFoundError:
                if attempt:
                    raise
    except Exception as exc:
        return {"ok": False, "owner": None, "error": str(exc)}


def _lease_key(session_id: str, owner_user_id=None) -> str:
    sid = _normalize_session_id(session_id)
    uid = paths.ACCOUNT_USER_ID if owner_user_id is None else str(owner_user_id)
    if uid and sid:
        return hashlib.sha256(uid.encode()).hexdigest()[:16] + "__" + sid
    return sid


def session_lock_path(cwd: str, session_id: str, owner_user_id=None) -> Path:
    return paths.SESSION_LOCKS_DIR / _cwd_hash(cwd) / f"{_lease_key(session_id, owner_user_id)}.lock"


def _acquire_session_lease(cwd: str, session_id: str) -> dict:
    try:
        sid = _lease_key(session_id)
        if not sid:
            return {"ok": False, "owner": None,
                    "error": "empty session id"}
        lock_dir = paths.SESSION_LOCKS_DIR / _cwd_hash(cwd)
        lock_dir.mkdir(parents=True, exist_ok=True)
        try:
            os.chmod(lock_dir, 0o700)
        except OSError:
            pass
        lock_path = lock_dir / f"{sid}.lock"
        payload = {
            "instance_id": _coord_instance_id(),
            "pid": os.getpid(),
            "acquired_at": time.time(),
        }
        # Atomic claim with content: write the full payload to a unique temp
        # file, then os.link() it into place. link() fails with
        # FileExistsError when the lock already exists, and the linked file
        # is never observed empty — unlike O_CREAT|O_EXCL, where a contender
        # can read the lock between creation and the first write and mistake
        # it for unowned. The old read-check-write sequence let two
        # simultaneous instances both see "no owner" and both claim the lease
        # (measured: 18% of concurrent attempts), so two /resume calls could
        # restore the same session and overwrite each other's autosave.
        tmp = lock_dir / f".{sid}.{uuid_hex()}.tmp"
        tmp.write_text(json.dumps(payload), encoding="utf-8")
        try:
            try:
                os.link(str(tmp), str(lock_path))
                owned = True
            except FileExistsError:
                owned = False
            except OSError as link_err:
                if link_err.errno not in (errno.EXDEV, errno.EPERM,
                                          errno.EOPNOTSUPP, errno.ENOTSUP):
                    raise
                # Filesystem without hardlink support: fall back to the
                # exclusive-create claim (small empty-file window remains,
                # but still far narrower than the old read-check-write).
                try:
                    fd = os.open(str(lock_path),
                                 os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
                    with os.fdopen(fd, "w", encoding="utf-8") as fh:
                        json.dump(payload, fh)
                    owned = True
                except FileExistsError:
                    owned = False
            if owned:
                _held_leases.add((_cwd_hash(cwd), sid))
                return {"ok": True, "owner": None}
        finally:
            try:
                tmp.unlink(missing_ok=True)
            except OSError:
                pass
        owner = _read_lease(lock_path)
        if owner is not None and owner.get("instance_id") == _coord_instance_id():
            _held_leases.add((_cwd_hash(cwd), sid))
            return {"ok": True, "owner": None}   # already ours
        if owner is not None and _pid_alive(int(owner.get("pid") or 0)):
            return {"ok": False, "owner": owner}  # held by a live peer
        # No owner, or a stale owner (pid dead) → take over. The rename is
        # atomic: if a second stale-breaker races us, only one os.replace()
        # lands and the loser's next acquire attempt sees the winner's live
        # pid and backs off.
        tmp = lock_dir / f".{sid}.{uuid_hex()}.tmp"
        tmp.write_text(json.dumps(payload), encoding="utf-8")
        try:
            os.replace(str(tmp), str(lock_path))
        except OSError:
            try:
                tmp.unlink(missing_ok=True)
            except OSError:
                pass
            # Lost the takeover race or the target vanished — re-read and
            # judge whoever owns it now.
            owner = _read_lease(lock_path)
            if owner is not None and owner.get("instance_id") == _coord_instance_id():
                _held_leases.add((_cwd_hash(cwd), sid))
                return {"ok": True, "owner": None}
            if owner is not None and _pid_alive(int(owner.get("pid") or 0)):
                return {"ok": False, "owner": owner}
            return {"ok": False, "owner": owner,
                    "error": "lease takeover race"}
        _held_leases.add((_cwd_hash(cwd), sid))
        return {"ok": True, "owner": None, "took_over": owner is not None}
    except FileNotFoundError:
        raise   # the caller retries: the lock directory was collected
    except OSError as exc:
        return {"ok": False, "owner": None, "error": str(exc)}


def release_session_lease(cwd: str, session_id: str) -> None:
    """Release ownership of a session (only if this instance owns it)."""
    try:
        sid = _lease_key(session_id)
        if not sid:
            return
        lock_path = paths.SESSION_LOCKS_DIR / _cwd_hash(cwd) / f"{sid}.lock"
        import file_lock
        with file_lock.guard(paths.SESSION_LOCKS_DIR / f".{_cwd_hash(cwd)}.claim", rank=file_lock.CLAIM):
            owner = _read_lease(lock_path)
            if owner is not None and owner.get("instance_id") == _coord_instance_id():
                lock_path.unlink(missing_ok=True)
            _held_leases.discard((_cwd_hash(cwd), sid))
    except OSError:
        pass


def release_all_leases() -> None:
    """Release every session lease this instance holds (process exit)."""
    for cwd_hash, sid in list(_held_leases):
        try:
            lock_path = paths.SESSION_LOCKS_DIR / cwd_hash / f"{sid}.lock"
            import file_lock
            with file_lock.guard(paths.SESSION_LOCKS_DIR / f".{cwd_hash}.claim", rank=file_lock.CLAIM):
                owner = _read_lease(lock_path)
                if owner is not None and owner.get("instance_id") == _coord_instance_id():
                    lock_path.unlink(missing_ok=True)
        except OSError:
            pass
    _held_leases.clear()


def _read_lease(lock_path: Path) -> Optional[dict]:
    try:
        return json.loads(lock_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _coord_instance_id() -> str:
    return paths.PROCESS_INSTANCE_ID


def _normalize_session_id(value: str) -> str:
    safe = re.sub(r"[^A-Za-z0-9_-]", "-", str(value or ""))[:64]
    return safe or ""


def uuid_hex() -> str:
    return uuid.uuid4().hex[:8]


# ── External writers (Helpwow over P2P or the local bridge) ─────────────
#
# Helpwow edits the same working directory as the CLI's own agent loop, but it
# does so *through this process* — the P2P filesystem RPC this CLI used to host (now the Helpwow kernel's)
# and the /api/local-fs endpoints in helpwo_server.py both write the disk from
# inside the CLI. That made the two agents invisible to each other here: the
# activation scan counts processes, and both writers live in one.
#
# These wrappers give an external client its own actor identity so the same
# L1 compare-and-swap and L2 write log that protect two CLI instances from
# each other now also protect a Helpwow frontend agent and a CLI backend agent
# working the same repository. Every one of them is best-effort: coordination
# is an accuracy improvement, never a reason for a file operation to fail
# because the bookkeeping itself broke.

# The two transports attach independently: a user can have the local bridge
# serving this machine's browser AND a remote Helpwow peered in at the same
# time. Sharing one actor name would let either one's teardown revoke the
# other's protection, so each gets its own.
HELPWO_ACTOR = "helpwo"
HELPWO_BRIDGE_ACTOR = "helpwo:bridge"
HELPWO_P2P_ACTOR = "helpwo:p2p"


def attach_external_actor(actor: str = HELPWO_ACTOR) -> None:
    """Declare an external writer; activates coordination for this process."""
    try:
        get_coord().attach_actor(actor)
    except Exception:
        pass


def detach_external_actor(actor: str = HELPWO_ACTOR) -> None:
    try:
        get_coord().detach_actor(actor)
    except Exception:
        pass


def note_external_read(abs_path: str, actor: str = HELPWO_ACTOR) -> dict:
    """Record what this external writer just saw. Returns note_read's answer."""
    try:
        return get_coord().note_read(abs_path, actor=actor)
    except Exception:
        return {"changed": False, "prev": ""}


def guard_external_write(abs_path: str, actor: str = HELPWO_ACTOR) -> Optional[str]:
    """CAS gate before an external writer overwrites a file.

    Returns None when the write is safe, or the reason it is not. A caller
    that gets a reason must refuse the write and say so — silently landing it
    is precisely the lost update this guards against.
    """
    try:
        return get_coord().assert_unchanged(abs_path, actor=actor)
    except Exception as exc:
        return f"file coordination unavailable: {exc}"


def note_external_write(abs_path: str, op: str = "write",
                        actor: str = HELPWO_ACTOR) -> None:
    """Record that this external writer landed a change."""
    try:
        coord = get_coord()
        coord.note_write(abs_path, actor=actor)
        coord.log_write(abs_path, op, actor=actor)
    except Exception:
        pass

"""Process-local file evidence for one foreground /retry turn.

The Git checkpoint remains available for /undo. A repository diff cannot tell
which writer changed a file, so retry only restores verified tool writes.
Never serialize these byte images into chat, diagnostics or agent state.
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import stat
import tempfile

import paths
import peer_coordination
import private_files
import snapshot

_MUTATIONS = frozenset(("fs.write", "fs.edit", "fs.multi_edit", "fs.delete"))
_MAX_BYTES = 32 * 1024 * 1024


def _read(path: Path):
    """Return (bytes, mode) or None for definite absence. Reject aliases."""
    if path.resolve() != path:
        raise ValueError("Path goes through a symbolic link")
    private_files.check(str(path), "read")
    try:
        info = path.lstat()
    except FileNotFoundError:
        return None
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        raise ValueError("Expected a regular file with a single link")
    if info.st_size > _MAX_BYTES:
        raise ValueError("File exceeds the retry memory limit")
    with path.open("rb") as stream:
        data = stream.read(_MAX_BYTES + 1)
        end = os.fstat(stream.fileno())
    if (not os.path.samestat(info, end) or len(data) != info.st_size
            or info.st_mtime_ns != end.st_mtime_ns):
        raise ValueError("File changed while it was being read")
    return data, stat.S_IMODE(info.st_mode)


def _fingerprint(image):
    if image is None:
        return None
    return hashlib.sha256(image[0]).digest(), image[1]


class TurnFiles:
    def __init__(self, cwd):
        self.root = Path(cwd).resolve()
        self.changes = {}
        self.unverified = False
        self.external = False
        self.size = 0

    def invoke(self, invoke, name, arguments, ctx, capabilities):
        """Capture the first before-image and the final successful result."""
        if name not in _MUTATIONS:
            if ({"process.exec", "fs.write", "browser.mutate", "agent.control"}.intersection(
                    capabilities or ()) or name.startswith(("mcp.", "storage."))):
                self.external = True
            return invoke(name, arguments, ctx)

        try:
            target = Path(os.path.abspath(os.path.join(ctx.cwd, arguments["path"])))
            relative = target.relative_to(self.root)
            if ".git" in relative.parts:
                raise ValueError("Git metadata")
        except (KeyError, TypeError, ValueError, OSError):
            result = invoke(name, arguments, ctx)
            if result.get("ok"):
                self.unverified = True
            return result

        with peer_coordination.write_guard(target):
            try:
                before = _read(target)
            except (OSError, ValueError, RuntimeError):
                result = invoke(name, arguments, ctx)
                if result.get("ok"):
                    self.unverified = True
                return result

            # An interrupted call may have committed before raising.
            try:
                result = invoke(name, arguments, ctx)
            except BaseException:
                self.unverified = True
                raise
            try:
                after = _read(target)
            except (OSError, ValueError, RuntimeError):
                self.unverified = True
                return result
            if before == after:
                return result
            if not result.get("ok") or (before is None and name != "fs.write"):
                self.unverified = True
                return result
            if target in self.changes:
                original, expected = self.changes[target]
                if expected != _fingerprint(before):
                    self.unverified = True
                    return result
            else:
                original = before
                self.size += len(before[0]) if before else 0
                if self.size > _MAX_BYTES:
                    self.unverified = True
                    return result
            if original == after:
                self.changes.pop(target, None)
                self.size -= len(original[0]) if original else 0
            else:
                self.changes[target] = original, _fingerprint(after)
            return result

    def _current(self, target):
        private_files.check(str(target), "write")
        current = _read(target)
        if _fingerprint(current) != self.changes[target][1]:
            raise ValueError(f"{target.name} changed after the tool ran")
        return current

    def restore(self, sha, run_id):
        """Check every path before touching any, including after approval."""
        if self.unverified:
            raise ValueError("The turn contains changes that cannot be safely restored")
        if sha and snapshot._git(str(self.root), "cat-file", "-e", f"{sha}^{{commit}}")[0]:
            raise ValueError("The turn's Git checkpoint is no longer available")
        if not self.changes:
            return [], None
        with peer_coordination.write_guard(*self.changes):
            for target in self.changes:
                self._current(target)
            base = paths.LAINTAS_HOME / "retry-trash"
            if base.is_symlink():
                raise ValueError("Retry trash must not be a symbolic link")
            base.mkdir(mode=0o700, parents=True, exist_ok=True)
            folder = Path(tempfile.mkdtemp(dir=base, prefix="turn-"))
            moved, backups = [], []
            for target, (before, _) in self.changes.items():
                current = self._current(target)
                if current is None:
                    continue
                rel = str(target.relative_to(self.root))
                dest = folder / ("files" if before is None else "modified") / rel
                dest.parent.mkdir(parents=True, exist_ok=True)
                with dest.open("xb") as stream:
                    stream.write(current[0])
                    stream.flush()
                    os.fsync(stream.fileno())
                (moved if before is None else backups).append(rel)
            manifest = dict(run_id=run_id, root=str(self.root), checkpoint=sha,
                            moved=moved, modified=backups)
            (folder / "manifest.json").write_text(json.dumps(manifest, indent=2),
                                                  encoding="utf-8")
            try:
                for target, (before, _) in self.changes.items():
                    self._current(target)
                    if before is None:
                        target.unlink()
                    else:
                        data, mode = before
                        peer_coordination.write_bytes_atomically(target, data)
                        target.chmod(mode)
                    if _read(target) != before:
                        raise ValueError(f"Could not verify {target.name}")
                    # The next turn must see this as our own write, otherwise
                    # cross-instance checks reject its first edit as stale.
                    coord = peer_coordination.get_coord()
                    coord.note_write(str(target))
                    coord.log_write(str(target), "retry")
            except (OSError, ValueError, RuntimeError) as exc:
                raise ValueError(f"Restore incomplete. Recovery copies: {folder}. {exc}") from exc
            return moved, folder

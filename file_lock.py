"""Per-file reentrant thread/process locks with an enforced lock order.

Acquire STORE (handoff/profile/adoption) -> SESSION (lifecycle) -> CLAIM
(lease/GC) -> WORKSPACE (file mutations). Different locks of the same rank
follow canonical path order.
Reentering an already held file is allowed. Never unlink a lock sidecar while
it may be held: a replacement inode would be a different process lock.
"""
from contextlib import contextmanager
import os
from pathlib import Path
import threading
import weakref

STORE = 10
SESSION = 20
CLAIM = 30
WORKSPACE = 40
_registry_mutex = threading.Lock()
_locks = weakref.WeakValueDictionary()
_local = threading.local()
# Parent directories already created by guard(), so the mkdir syscall is
# paid once per directory instead of once per lock acquisition. Entries are
# dropped again if the lock file open reports the directory is gone.
_created_dirs: set = set()


class LockOrderError(RuntimeError):
    pass


def _after_fork():
    global _registry_mutex, _locks, _local, _created_dirs
    _registry_mutex = threading.Lock()
    _locks = weakref.WeakValueDictionary()
    _local = threading.local()
    _created_dirs = set()


if hasattr(os, "register_at_fork"):
    os.register_at_fork(after_in_child=_after_fork)


def _ensure_parent(path):
    """Create path's parent directory once; forget it if it vanished."""
    parent = str(path.parent)
    with _registry_mutex:
        if parent in _created_dirs:
            return
    path.parent.mkdir(parents=True, exist_ok=True)
    with _registry_mutex:
        _created_dirs.add(parent)


@contextmanager
def guard(path, *, rank=STORE, shared=False):
    path = Path(path).resolve()
    key = os.path.normcase(str(path))
    held = getattr(_local, "held", None)
    if held is None:
        held = _local.held = {}
    if key in held:
        held_rank, _held_key, held_shared, held_handle = held[key]
        if held_rank != rank:
            raise LockOrderError("The same lock was requested with a different rank")
        if held_shared and not shared:
            # Re-entering a shared lock for exclusive mutation must upgrade
            # the underlying flock instead of silently mutating under LOCK_SH.
            import fcntl
            fcntl.flock(held_handle.fileno(), fcntl.LOCK_EX)
            held[key] = (held_rank, _held_key, False, held_handle)
        yield
        return
    order = (rank, key)
    if held and order <= max((v[0], v[1]) for v in held.values()):
        raise LockOrderError("Lock order must be STORE -> SESSION -> CLAIM -> WORKSPACE, then canonical path order")
    # This mutex only protects the lock table. Never wait on a file or run a
    # caller's critical section while holding it.
    with _registry_mutex:
        mutex = _locks.get(key)
        if mutex is None:
            mutex = threading.RLock()
            _locks[key] = mutex
    with mutex:
        _ensure_parent(path)
        try:
            handle = path.open("a+b")
        except FileNotFoundError:
            # The parent was removed after we cached it; recreate and retry.
            with _registry_mutex:
                _created_dirs.discard(str(path.parent))
            _ensure_parent(path)
            handle = path.open("a+b")
        with handle:
            import fcntl
            fcntl.flock(handle.fileno(),
                        fcntl.LOCK_SH if shared else fcntl.LOCK_EX)
            held[key] = (rank, key, bool(shared), handle)
            try:
                yield
            finally:
                held.pop(key, None)
                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)

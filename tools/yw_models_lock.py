"""Exclusive file lock for yw_models.state_lock: fcntl on POSIX, msvcrt on Windows."""
import contextlib
import errno
import time

try:
    import fcntl
except ImportError:
    fcntl = None
try:
    import msvcrt
except ImportError:
    msvcrt = None

# msvcrt.LK_LOCK tries for about 10 seconds, then raises one of these.
DEADLOCK_ERRNOS = {errno.EDEADLK, getattr(errno, "EDEADLOCK", errno.EDEADLK)}
MAX_RETRIES = 6
RETRY_SLEEP_SECONDS = 0.1


def _acquire_msvcrt(handle, max_retries, sleep_fn):
    for attempt in range(max_retries + 1):
        handle.seek(0)  # msvcrt locks from the current position
        try:
            msvcrt.locking(handle.fileno(), msvcrt.LK_LOCK, 1)
            return
        except OSError as exc:
            if exc.errno not in DEADLOCK_ERRNOS or attempt == max_retries:
                raise
        sleep_fn(RETRY_SLEEP_SECONDS)


@contextlib.contextmanager
def file_lock(lock_file, max_retries=MAX_RETRIES, sleep_fn=time.sleep):
    """Hold an exclusive lock on lock_file. The retry limits apply to Windows only."""
    if fcntl is None and msvcrt is None:
        raise RuntimeError("no file locking available: neither fcntl nor msvcrt can be imported")
    lock_file.parent.mkdir(parents=True, exist_ok=True)
    with open(lock_file, "a+b") as handle:
        if fcntl is not None:
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
        else:
            _acquire_msvcrt(handle, max_retries, sleep_fn)
            try:
                yield
            finally:
                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)

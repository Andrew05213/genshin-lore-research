"""Operating-system primitives shared by source builds, not evidence logic."""
from __future__ import annotations

from collections import deque
from collections.abc import Iterable, Iterator
from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
import time


_PREFETCH_BYTES = 256 * 1024


def _read_small_file(path: Path) -> bytes | None:
    # Never queue a whole TextMap or rely on an earlier stat to bound memory.
    with path.open("rb") as stream:
        raw = stream.read(_PREFETCH_BYTES + 1)
    return raw if len(raw) <= _PREFETCH_BYTES else None


def ordered_file_bytes(
    root: Path, names: Iterable[str], *, workers: int | None = None,
) -> Iterator[tuple[str, bytes]]:
    """Overlap Windows file-open latency for an already qualified inventory.

    Each pass opens its own files. Deliver bytes and errors in inventory order,
    with at most two requests per worker outstanding. Oversize files are read
    in full only as the caller reaches them. No parsing or SQLite in workers.
    """
    if workers is None:
        workers = min(16, (os.cpu_count() or 1) * 2) if os.name == "nt" else 1
    if workers < 1:
        raise ValueError("file reader count must be positive")
    if workers == 1:
        for name in names:
            yield name, (root / name).read_bytes()
        return

    pending = deque()
    iterator = iter(names)
    with ThreadPoolExecutor(max_workers=workers, thread_name_prefix="source-io") as pool:
        try:
            while True:
                while len(pending) < 2 * workers:
                    name = next(iterator, None)
                    if name is None:
                        break
                    pending.append((name, pool.submit(_read_small_file, root / name)))
                if not pending:
                    break
                name, future = pending.popleft()
                raw = future.result()
                yield name, raw if raw is not None else (root / name).read_bytes()
        finally:
            for _, future in pending:
                future.cancel()


def lock_exclusive(descriptor, *, blocking=True):
    """Lock the stable sibling lock file; never substitute a no-op on Windows."""
    fd = descriptor if isinstance(descriptor, int) else descriptor.fileno()
    if os.name != "nt":
        import fcntl
        fcntl.flock(fd, fcntl.LOCK_EX | (0 if blocking else fcntl.LOCK_NB))
        return
    import errno
    import msvcrt
    position = os.lseek(fd, 0, os.SEEK_CUR)
    try:
        while True:
            os.lseek(fd, 0, os.SEEK_SET)
            try:
                msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
                return
            except OSError as exc:
                if not blocking or exc.errno not in (errno.EACCES, errno.EDEADLK):
                    raise
                time.sleep(0.05)
    finally:
        os.lseek(fd, position, os.SEEK_SET)


def unlock(descriptor):
    fd = descriptor if isinstance(descriptor, int) else descriptor.fileno()
    if os.name != "nt":
        import fcntl
        fcntl.flock(fd, fcntl.LOCK_UN)
        return
    import msvcrt
    position = os.lseek(fd, 0, os.SEEK_CUR)
    try:
        os.lseek(fd, 0, os.SEEK_SET)
        msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
    finally:
        os.lseek(fd, position, os.SEEK_SET)


def sync_directory(directory: Path):
    """POSIX directory durability; Windows has no portable directory fsync.

    Publication must still use exclusive creation/linking and fsync the file.
    This is a durability boundary, not permission to overwrite an output.
    """
    if os.name == "nt":
        return
    fd = os.open(directory, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def peak_rss_bytes():
    if os.name != "nt":
        import resource
        import sys
        value = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        return int(value if sys.platform == "darwin" else value * 1024)
    import ctypes
    from ctypes import wintypes

    class Counters(ctypes.Structure):
        _fields_ = [("cb", wintypes.DWORD), ("PageFaultCount", wintypes.DWORD)] + [
            (name, ctypes.c_size_t) for name in (
                "PeakWorkingSetSize", "WorkingSetSize", "QuotaPeakPagedPoolUsage",
                "QuotaPagedPoolUsage", "QuotaPeakNonPagedPoolUsage",
                "QuotaNonPagedPoolUsage", "PagefileUsage", "PeakPagefileUsage")]

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.GetCurrentProcess.restype = wintypes.HANDLE
    get_info = ctypes.WinDLL("psapi", use_last_error=True).GetProcessMemoryInfo
    get_info.argtypes = (wintypes.HANDLE, ctypes.POINTER(Counters), wintypes.DWORD)
    get_info.restype = wintypes.BOOL
    counters = Counters()
    counters.cb = ctypes.sizeof(counters)
    if not get_info(kernel.GetCurrentProcess(), ctypes.byref(counters), counters.cb):
        return None
    return int(counters.PeakWorkingSetSize)

"""Bounded, resumable transport for immutable ciphertext. Never receives a decryption key."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
import http.client
import os
import queue
import ssl
import stat
import threading
import time
from urllib.parse import urlsplit
import uuid

from desktop.backend.offline import file_seal, require

SUFFIX = ".glrchunk"


def regular(path):
    try:
        meta = path.lstat()
    except FileNotFoundError:
        return False
    require(stat.S_ISREG(meta.st_mode) and meta.st_nlink == 1
            and not getattr(meta, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT,
            "下载缓存存在链接或异常文件，请另选资料目录。")
    return True


@contextmanager
def exclusive_cache(folder):
    folder.mkdir(parents=True, exist_ok=True)
    require(not folder.is_symlink() and not folder.is_junction(), "请勿使用链接目录作为下载缓存。")
    path = folder / ".lock"
    regular(path)
    with path.open("a+b") as lock:
        if not lock.tell():
            lock.write(b"\0")
            lock.flush()
        lock.seek(0)
        try:
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            raise ValueError("另一安装进程正在使用这个下载目录，请稍后重试。") from exc
        yield


def checked(path, seal):
    return (regular(path) and path.stat().st_size == seal["size_bytes"]
            and file_seal(path) == seal)


def preserve(path):
    # Isolate broken bytes without overwriting a user file or reusing a bad prefix.
    path.rename(path.with_name(path.name + ".bad-" + uuid.uuid4().hex))


def existing(target, partial, seal):
    """Return the amount of reusable data. Verify full objects even on a warm run."""
    if checked(target, seal):
        return seal["size_bytes"]
    if regular(target):
        preserve(target)
    if not regular(partial):
        return 0
    size = partial.stat().st_size
    if size < seal["size_bytes"]:
        return size
    if checked(partial, seal):
        partial.rename(target)
        return size
    preserve(partial)
    return 0


class Meter:
    def __init__(self, total, resumed, label, *, show_rate=False):
        self.total = total
        self.done = resumed
        self.label = label
        self.show_rate = show_rate
        self.speed = 0
        self.sample = (time.monotonic(), resumed)
        self.last = 0
        self.lock = threading.Lock()
        self.add(0)

    def add(self, size):
        with self.lock:
            self.done += size
            now = time.monotonic()
            if now - self.last < (0.8 if self.show_rate else 0.4) and self.done != self.total:
                return
            self.last = now
            text = self.label
            if self.total >= 1_000_000:
                text += f"  ·  {self.done / 1e9:.2f} / {self.total / 1e9:.2f} GB"
            print(f"GLR_PROGRESS={self.done * 100 // self.total} {text}", flush=True)
            elapsed = now - self.sample[0]
            if self.show_rate and elapsed >= 0.75 and self.done < self.total:
                rate = (self.done - self.sample[1]) / elapsed
                self.sample = (now, self.done)
                if rate > 0:
                    self.speed = rate if not self.speed else self.speed * 0.7 + rate * 0.3
                    seconds = max(1, round((self.total - self.done) / self.speed))
                    print(f"GLR_RATE={self.speed / 1e6:.2f} MB/s  ·  下载剩余约 "
                          f"{seconds // 60:02d}:{seconds % 60:02d}", flush=True)


def receive(connection, path, partial, offset, size, progress, stop):
    headers = {"Accept-Encoding": "identity", "User-Agent": "GLR-Setup/1"}
    if offset:
        headers["Range"] = f"bytes={offset}-"
    connection.request("GET", path, headers=headers)
    with connection.getresponse() as response:
        if response.status in (408, 429, 500, 502, 503, 504):
            raise ConnectionError("下载服务暂不可用。")
        require(response.status in (200, 206), f"下载服务返回 HTTP {response.status}，请核对下载地址。")
        require(response.getheader("Content-Encoding", "identity").lower() == "identity",
                "下载服务必须提供未经转换的原始加密文件。")
        if response.status == 206:
            require(offset and response.getheader("Content-Range") == f"bytes {offset}-{size-1}/{size}",
                    "下载服务返回了错误的续传范围。")
        else:
            # A server may legally ignore Range and return the entire object.
            require(response.getheader("Content-Range") is None, "下载服务返回了异常的内容范围。")
            progress.add(-offset)
            offset = 0
        length = response.getheader("Content-Length")
        require(length is None or length == str(size - offset), "下载文件长度与清单不符。")
        if regular(partial):
            require(not offset or partial.stat().st_size == offset, "续传文件已被其他程序修改。")
            mode = "ab" if offset else "wb"
        else:
            require(not offset, "找不到续传文件。")
            mode = "xb"
        with partial.open(mode) as output:
            remaining = size - offset
            while remaining:
                if stop.is_set():
                    return
                data = response.read(min(remaining, 256 * 1024))
                if not data:
                    raise ConnectionError("下载中断。")
                output.write(data)
                progress.add(len(data))
                remaining -= len(data)
            require(not response.read(1), "下载服务返回了多余数据。")


def download_one(connection, base_path, target, partial, seal, progress, stop):
    size = seal["size_bytes"]
    for attempt in range(3):
        if stop.is_set():
            return
        offset = partial.stat().st_size if regular(partial) else 0
        try:
            if offset < size:
                receive(connection, base_path + "/" + target.name, partial, offset, size, progress, stop)
            if stop.is_set():
                return
            if not checked(partial, seal):
                progress.add(-partial.stat().st_size)
                preserve(partial)
                if attempt == 2:
                    raise ValueError("加密分块校验未通过，请检查下载源。")
                connection.close()
                continue
            require(not os.path.lexists(target), "缓存目标已存在，已停止写入。")
            partial.rename(target)
            return
        except ssl.SSLError as exc:
            raise ValueError("无法验证下载服务的 HTTPS 连接。") from exc
        except (http.client.HTTPException, OSError) as exc:
            connection.close()
            if attempt == 2:
                raise ValueError("下载中断，已保留进度。检查网络和磁盘后可在原目录重试。") from exc
            stop.wait(0.5 * (2**attempt))


def download(base, folder, objects, label, *, reserve=0, cached_only=False):
    """Validate cached objects, preflight missing space, then make bounded parallel requests."""
    from desktop.backend import offline

    url = urlsplit(base)
    tasks = queue.SimpleQueue()
    total = reused = 0
    for seal in objects:
        target = folder / (seal["sha256"] + SUFFIX)
        partial = target.with_suffix(SUFFIX + ".part")
        size = seal["size_bytes"]
        offset = existing(target, partial, seal)
        total += size
        reused += offset
        if offset < size:
            tasks.put((target, partial, seal))
    require(offline.available_headroom(folder.parent, folder) >= total - reused + reserve + 4_000_000,
            "空间不足，请为加密缓存和解压后的资料预留空间。")
    if reused:
        print(f"GLR_PHASE=复用本机下载进度  ·  {reused / 1e6:.1f} MB", flush=True)
    meter = Meter(total, reused, label, show_rate=bool(reserve) and not cached_only)
    if tasks.empty():
        return
    require(not cached_only, "已下载的分块缺失或损坏。请在同一目录继续下载。")
    stop = threading.Event()

    def worker():
        # The caller has already checked the origin. Direct requests never use
        # ambient cookies, .netrc, redirects, or credentials from another setup step.
        cls = http.client.HTTPSConnection if url.scheme == "https" else http.client.HTTPConnection
        conn = cls(url.hostname, url.port, timeout=25)
        try:
            while not stop.is_set():
                try:
                    args = tasks.get_nowait()
                except queue.Empty:
                    break
                download_one(conn, url.path.rstrip("/"), *args, meter, stop)
        except BaseException:
            stop.set()
            raise
        finally:
            conn.close()

    workers = min(6, tasks.qsize())
    with ThreadPoolExecutor(max_workers=workers, thread_name_prefix="glr-download") as pool:
        futures = [pool.submit(worker) for _ in range(workers)]
        for future in futures:
            future.result()

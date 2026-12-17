"""Loopback-only test origin for a quick-install export. No listings or arbitrary files."""
from __future__ import annotations

import argparse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import os
from pathlib import Path
import re
import subprocess
import threading
import time


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *args):
        pass

    def do_GET(self):
        if not re.fullmatch(r"/[0-9a-f]{64}\.glrchunk", self.path):
            return self.send_error(404)
        path = self.server.root / self.path[1:]
        if not path.is_file() or path.is_symlink() or path.stat().st_nlink != 1:
            return self.send_error(404)
        length = path.stat().st_size
        byte_range = self.headers.get("Range")
        offset = 0
        if byte_range is not None:
            match = re.fullmatch(r"bytes=([0-9]{1,12})-", byte_range)
            if not match or int(match[1]) >= length:
                return self.send_error(416)
            offset = int(match[1])
        self.send_response(206 if byte_range else 200)
        if byte_range:
            self.send_header("Content-Range", f"bytes {offset}-{length - 1}/{length}")
        self.send_header("Content-Type", "application/octet-stream")
        self.send_header("Content-Length", str(length - offset))
        self.send_header("Accept-Ranges", "bytes")
        self.end_headers()
        with self.server.lock:
            self.server.requests += 1
            self.server.resumes += bool(byte_range)
        try:
            with path.open("rb") as src:
                src.seek(offset)
                while data := src.read(128 * 1024):
                    self.server.throttle(len(data))
                    self.wfile.write(data)
        except ConnectionError:
            self.close_connection = True


class PreviewServer(ThreadingHTTPServer):
    def __init__(self, root, port=0, mbps=0, handler=Handler):
        self.root = Path(root).resolve(strict=True)
        self.rate = mbps * 1_000_000 / 8
        self.lock = threading.Lock()
        self.next_time = 0
        self.requests = self.resumes = self.transferred = 0
        super().__init__(("127.0.0.1", port), handler)

    @property
    def base(self):
        return f"http://127.0.0.1:{self.server_port}"

    def throttle(self, count):
        with self.lock:
            self.transferred += count
            if not self.rate:
                return
            self.next_time = max(time.monotonic(), self.next_time) + count / self.rate
            delay = self.next_time - time.monotonic()
        if delay > 0:
            time.sleep(delay)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path, help="The folder produced by build_quick.py create")
    parser.add_argument("--port", type=int, default=17862)
    parser.add_argument("--mbps", type=float, default=0, help="Aggregate test rate in decimal Mbit/s")
    parser.add_argument("--installer", type=Path, help="Launch this local setup and stop the server on exit")
    args = parser.parse_args()
    if args.mbps < 0 or not 1 <= args.port <= 65535:
        parser.error("Invalid port or bandwidth")
    if not args.directory.is_dir() or not any(args.directory.glob("*.glrchunk")):
        parser.error("No encrypted files found")
    if args.installer and (os.name != "nt" or args.installer.name != "Genshin-Lore-Research-Setup.exe"
                           or not args.installer.is_file()):
        parser.error("Expected a local Windows setup executable")
    with PreviewServer(args.directory, args.port, args.mbps) as server:
        print("本机试装地址", server.base, flush=True)
        if args.installer:
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                subprocess.run([args.installer.resolve()], check=True)
            finally:
                server.shutdown()
                thread.join()
        else:
            try:
                server.serve_forever()
            except KeyboardInterrupt:
                pass
        print(f"请求 {server.requests} 次，续传 {server.resumes} 次，传输 {server.transferred} 字节。")


if __name__ == "__main__":
    main()

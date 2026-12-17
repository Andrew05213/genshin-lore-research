"""Create private access to a verified Windows runtime. Never uploads anything."""
from __future__ import annotations

import argparse
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from hashlib import sha256
import os
from pathlib import Path
import sys
import tempfile
import time

from cryptography.hazmat.primitives.ciphers.aead import AESGCM
import zstandard

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT), str(ROOT / "src")]
from desktop.backend import offline, quick  # noqa: E402
from desktop.backend.offline import require  # noqa: E402


def check_private_path(path):
    require(path.suffix.lower() == ".glrkey" and not os.path.lexists(path)
            and not any(path.parent.glob("*" + quick.SUFFIX)),
            "请在下载目录之外选择新的 .glrkey 文件，单独保管。")


def write_access(path, access):
    check_private_path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    data = quick.encode(access)
    require(len(data) <= quick.KEY_LIMIT, "下载凭证过长。")
    with open(path, "xb", opener=lambda p, flags: os.open(p, flags, 0o600)) as stream:
        stream.write(data)


def repoint(previous, base, target):
    """Change hosting without re-encrypting any files or disclosing a key in a URL."""
    access = quick.read_access(previous)
    access["base"] = quick.base_url(base)
    write_access(target, access)


def verify_output(output, access_file):
    """Authenticate the exact hosting directory and rehash plaintext in memory only."""
    output = Path(output)
    require(output.is_dir() and not output.is_symlink() and not output.is_junction(),
            "请选择实际的加密下载目录。")
    access = quick.read_access(access_file)
    key = bytes.fromhex(access["key"])
    data = quick.read_object(output, access["catalog"])
    catalog = quick.parse(quick.decrypt(key, b"catalog", data))
    files = quick.validate_catalog(catalog, access)
    objects = [access["catalog"]] + [obj for record in files.values() for obj in record["chunks"]]
    expected = {obj["sha256"] + quick.SUFFIX for obj in objects}
    require({p.name for p in output.iterdir()} == expected, "下载目录有缺失或多余文件，请勿上传。")

    def check(name):
        record = files[name]
        size = record["seal"]["size_bytes"]
        hasher = sha256()
        for index, obj in enumerate(record["chunks"]):
            block = quick.unpack_block(key, name, index, quick.read_object(output, obj),
                                       min(quick.BLOCK, size - index * quick.BLOCK))
            hasher.update(block)
        require(hasher.hexdigest() == record["seal"]["sha256"], "还原后的文件摘要不匹配。")

    with ThreadPoolExecutor(max_workers=3) as pool:
        list(pool.map(check, sorted(files, key=lambda n: -files[n]["seal"]["size_bytes"])))
    require({p.name for p in output.iterdir()} == expected, "核验期间目录内容发生变化。")
    print(f"核验通过。共 {len(objects)} 个加密文件，{sum(o['size_bytes'] for o in objects):,} 字节。"
          f"还原核验了 {len(files)} 个资料文件，未写出明文。")


def encrypt_object(folder, key, identity, plain):
    nonce = os.urandom(12)
    data = nonce + AESGCM(key).encrypt(nonce, plain, quick.AAD + identity)
    seal = {"sha256": quick.digest(data), "size_bytes": len(data)}
    with (folder / (seal["sha256"] + quick.SUFFIX)).open("xb") as stream:
        stream.write(data)
    return seal


def split_files(folder, key, sources, workers, level):
    """Hash each input once and cap the number of live compression buffers."""
    files = {}
    pending = {}
    total = sum(size for _, size in sources.values())
    done, last = 0, -1

    def pack(name, index, block):
        frame = zstandard.ZstdCompressor(level=level).compress(block)
        return encrypt_object(folder, key, quick.block_id(name, index), frame)

    def collect():
        nonlocal done, last
        finished, _ = wait(pending, return_when=FIRST_COMPLETED)
        for task in finished:
            name, index, size = pending.pop(task)
            files[name]["chunks"][index] = task.result()
            done += size
        if done * 100 // total != last:
            last = done * 100 // total
            print(f"GLR_PROGRESS={last} 压缩并加密本机资料", flush=True)

    with ThreadPoolExecutor(max_workers=workers, thread_name_prefix="glr-package") as pool:
        for name, (path, size) in sources.items():
            hasher = sha256()
            chunks = []
            files[name] = {"chunks": chunks}
            with path.open("rb") as src:
                for offset in range(0, size, quick.BLOCK):
                    if len(pending) >= workers + 1:
                        collect()
                    block = src.read(min(quick.BLOCK, size - offset))
                    require(len(block) == min(quick.BLOCK, size - offset), "制包期间资料文件被截断。")
                    hasher.update(block)
                    index = len(chunks)
                    chunks.append(None)
                    pending[pool.submit(pack, name, index, block)] = (name, index, len(block))
                require(not src.read(1), "制包期间资料文件长度发生变化。")
            files[name]["seal"] = {"sha256": hasher.hexdigest(), "size_bytes": size}
        while pending:
            collect()
    return files


def create(config, output, access_file, base, *, workers=4, level=12):
    base = quick.base_url(base)
    output = Path(output).absolute()
    access_file = Path(access_file).absolute()
    check_private_path(access_file)
    require(not os.path.lexists(output) and not access_file.resolve().is_relative_to(output.resolve())
            and not output.resolve().is_relative_to(access_file.resolve()),
            "请指定全新的下载目录，并将凭证单独保存在其他目录中。")
    require(1 <= workers <= 16 and 1 <= level <= 19, "请检查压缩线程数及级别。")
    root, semantic, stages, sources = offline.qualified_sources(config)
    total = sum(size for _, size in sources.values())
    require(total <= quick.MAX_TOTAL and offline.available_headroom(root, output.parent)
            >= total + total // 100 + quick.MAX_CATALOG, "制包目录空间不足或资料超过版本限制。")
    output.parent.mkdir(parents=True, exist_ok=True)
    stage = Path(tempfile.mkdtemp(dir=output.parent, prefix=".encrypt-"))
    key = AESGCM.generate_key(bit_length=256)
    print("GLR_PHASE=压缩并加密本机资料", flush=True)
    files = split_files(stage, key, sources, workers, level)
    offline.check_seals(root, stages, semantic, {name: record["seal"] for name, record in files.items()})
    catalog = {"format": quick.FORMAT, "snapshot": offline.SNAPSHOT, "semantic": semantic, "files": files}
    core = offline.members(False)
    sizes = [0, 0]
    for name, record in files.items():
        sizes[name not in core] += sum(c["size_bytes"] for c in record["chunks"])
    access = {"format": quick.FORMAT, "base": base, "key": key.hex(),
              "catalog": encrypt_object(stage, key, b"catalog", quick.encode(catalog)),
              "basicBytes": sizes[0], "extraBytes": sizes[1]}
    require(quick.seal_ok(access["catalog"], quick.MAX_CATALOG), "加密清单过大。")
    quick.validate_catalog(catalog, access)
    write_access(access_file, access)
    offline.publish_directory(stage, output)
    print(f"基础资料 {sizes[0]:,} 字节，语义附加包 {sizes[1]:,} 字节，"
          f"共 {sum(len(f['chunks']) for f in files.values()) + 1} 个加密文件。")
    print("仅下载目录包含可供服务器读取的分块。请单独保管 .glrkey，切勿放入下载目录。")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    build = commands.add_parser("create", help="Verify a local source build, compress and encrypt")
    build.add_argument("--config", required=True, type=Path)
    build.add_argument("--output", required=True, type=Path, help="New folder for encrypted objects only")
    build.add_argument("--workers", type=int, default=4)
    build.add_argument("--level", type=int, default=12)
    move = commands.add_parser("repoint", help="Issue another access file for a new HTTPS directory")
    move.add_argument("--from-key", required=True, type=Path)
    check = commands.add_parser("verify", help="Verify exact encrypted directory contents entirely locally")
    check.add_argument("--output", required=True, type=Path)
    check.add_argument("--access", required=True, type=Path)
    for command in (build, move):
        command.add_argument("--base", required=True, help="HTTPS folder (HTTP only for loopback tests)")
        command.add_argument("--access", required=True, type=Path, help="New private .glrkey outside the server")
    args = parser.parse_args()
    started = time.monotonic()
    if args.command == "create":
        create(args.config, args.output, args.access, args.base, workers=args.workers, level=args.level)
    elif args.command == "verify":
        verify_output(args.output, args.access)
    else:
        repoint(args.from_key, args.base, args.access)
    print(f"完成。用时 {time.monotonic() - started:.1f} 秒。")


if __name__ == "__main__":
    main()

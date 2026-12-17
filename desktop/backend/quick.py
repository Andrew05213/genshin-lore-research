"""Install a private 7.3 runtime from immutable, encrypted HTTP objects.

Only a separately trusted local access file supplies an origin, a release key
and the expected encrypted catalog. No paths or commands come from the host.
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed
import hashlib
import json
import os
from pathlib import Path
import re
import tempfile
import threading
from urllib.parse import urlsplit

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
import zstandard

from desktop.backend import offline, transfer
from desktop.backend.offline import require

FORMAT = "glr-quick-7.3-v1"
BLOCK = 32 * 1024 * 1024
MAX_OBJECT = BLOCK + 1024 * 1024
MAX_CATALOG = 2 * 1024 * 1024
MAX_TOTAL = 64 * 1024**3
CACHE = ".glr-downloads"
SUFFIX = transfer.SUFFIX
KEY_NAME = "Genshin-Lore-Research-7.3.glrkey"
KEY_LIMIT = 4096
HEX = re.compile("[0-9a-f]{64}")
AAD = FORMAT.encode() + b"\0"


def digest(data):
    return hashlib.sha256(data).hexdigest()


def encode(value):
    return json.dumps(value, separators=(",", ":"), sort_keys=True).encode("ascii")


def parse(data):
    def unique(items):
        result = dict(items)
        require(len(result) == len(items), "资料清单存在重复字段。")
        return result

    try:
        value = json.loads(data.decode("utf-8-sig"), object_pairs_hook=unique)
        require(isinstance(value, dict), "资料清单格式错误。")
        return value
    except (UnicodeError, json.JSONDecodeError, RecursionError) as exc:
        raise ValueError("无法读取下载凭证或资料清单。") from exc


def base_url(base):
    """One origin, no credentials, ambiguous escaping, redirects or query tokens."""
    error = "下载地址须为 HTTPS 目录，不含凭据、查询参数或片段。"
    require(isinstance(base, str) and 0 < len(base) <= 1024
            and re.fullmatch(r"[A-Za-z0-9:/._~\[\]-]+", base), error)
    url = urlsplit(base)
    require(url.hostname and url.port != 0 and not url.netloc.endswith(":")
            and (url.scheme == "https" or
                 url.scheme == "http" and url.hostname in ("127.0.0.1", "::1"))
            and not {"..", "."}.intersection(url.path.split("/")), error)
    return base.rstrip("/")


def seal_ok(record, limit):
    return (isinstance(record, dict) and set(record) == {"sha256", "size_bytes"}
            and isinstance(record["sha256"], str) and HEX.fullmatch(record["sha256"])
            and type(record["size_bytes"]) is int and 0 < record["size_bytes"] <= limit)


def read_access(path, expected=None):
    path = Path(path)
    require(path.suffix.lower() == ".glrkey" and path.is_file() and not path.is_symlink(),
            "请使用可信来源单独提供的 .glrkey 下载凭证。")
    with path.open("rb") as stream:
        data = stream.read(KEY_LIMIT + 1)
    require(len(data) <= KEY_LIMIT and (expected is None or digest(data) == expected),
            "下载凭证过大或已变更。请重新选择。")
    access = parse(data)
    require(set(access) == {"format", "base", "key", "catalog", "basicBytes", "extraBytes"}
            and access["format"] == FORMAT and isinstance(access["key"], str)
            and HEX.fullmatch(access["key"]) and seal_ok(access["catalog"], MAX_CATALOG)
            and type(access["basicBytes"]) is int and 0 < access["basicBytes"] <= MAX_TOTAL
            and type(access["extraBytes"]) is int and 0 <= access["extraBytes"] <= MAX_TOTAL,
            "下载凭证不完整或版本不匹配。")
    access["base"] = base_url(access["base"])
    require(access["key"] not in access["base"].lower(), "请勿将下载密钥放入地址。")
    return access


def block_id(name, index):
    return name.encode("utf-8") + b"\0" + str(index).encode("ascii")


def decrypt(key, identity, data):
    require(len(data) > 28, "加密分块不完整。")
    try:
        return AESGCM(key).decrypt(data[:12], data[12:], AAD + identity)
    except InvalidTag as exc:
        raise ValueError("资料认证失败，请检查下载凭证是否与资料版本匹配。") from exc


def validate_catalog(catalog, access):
    error = "加密资料清单与 7.3 版本不匹配或不完整。"
    require(set(catalog) == {"format", "snapshot", "semantic", "files"}
            and catalog["format"] == FORMAT and catalog["snapshot"] == offline.SNAPSHOT
            and type(catalog["semantic"]) is bool and isinstance(catalog["files"], dict)
            and set(catalog["files"]) == offline.members(catalog["semantic"]), error)
    core = offline.members(False)
    sizes = [0, 0]
    total = 0
    ids = {access["catalog"]["sha256"]}
    for name, record in catalog["files"].items():
        require(isinstance(record, dict) and set(record) == {"seal", "chunks"}
                and seal_ok(record["seal"], MAX_TOTAL)
                and isinstance(record["chunks"], list), error)
        size = record["seal"]["size_bytes"]
        total += size
        require(total <= MAX_TOTAL and len(record["chunks"]) == (size + BLOCK - 1) // BLOCK, error)
        for chunk in record["chunks"]:
            require(seal_ok(chunk, MAX_OBJECT) and chunk["size_bytes"] > 28
                    and chunk["sha256"] not in ids, error)
            ids.add(chunk["sha256"])
            sizes[name not in core] += chunk["size_bytes"]
    require(sizes == [access["basicBytes"], access["extraBytes"]], error)
    return catalog["files"]


def unpack_block(key, name, index, data, size):
    frame = decrypt(key, block_id(name, index), data)
    try:
        require(zstandard.frame_content_size(frame) == size,
                "分块解压长度与清单不符。")
        plain = zstandard.ZstdDecompressor(max_window_size=BLOCK).decompress(
            frame, max_output_size=size, allow_extra_data=False)
        require(len(plain) == size, "资料分块长度不匹配。")
        return plain
    except zstandard.ZstdError as exc:
        raise ValueError("资料分块解压失败。") from exc


def read_object(cache, seal):
    path = cache / (seal["sha256"] + SUFFIX)
    require(transfer.regular(path), "未找到资料分块。")
    with path.open("rb") as stream:
        data = stream.read(seal["size_bytes"] + 1)
    require(len(data) == seal["size_bytes"] and digest(data) == seal["sha256"],
            "本机下载缓存已变更，请重试。")
    return data


def restore(cache, key, stage, files, total):
    progress = transfer.Meter(total, 0, "解密并核验资料")
    stop = threading.Event()

    def extract(name):
        if stop.is_set():
            return
        record = files[name]
        target = stage / name
        target.parent.mkdir(parents=True, exist_ok=True)
        hasher = hashlib.sha256()
        size = record["seal"]["size_bytes"]
        with target.open("xb") as out:
            for index, chunk in enumerate(record["chunks"]):
                if stop.is_set():
                    return
                plain = unpack_block(key, name, index, read_object(cache, chunk),
                                     min(BLOCK, size - index * BLOCK))
                hasher.update(plain)
                out.write(plain)
                progress.add(len(plain))
            require(out.tell() == size and hasher.hexdigest() == record["seal"]["sha256"],
                    "解密后的资料文件校验未通过。")

    names = sorted(files, key=lambda name: -files[name]["seal"]["size_bytes"])
    with ThreadPoolExecutor(max_workers=3, thread_name_prefix="glr-restore") as pool:
        tasks = [pool.submit(extract, name) for name in names]
        try:
            for task in as_completed(tasks):
                task.result()
        except BaseException:
            stop.set()
            raise


def destination(data, semantic):
    return Path(data) / ("quick-7.3" if semantic else "quick-7.3-basic")


def install(access_file, data, semantic, *, expected=None, download_only=False, cached_only=False):
    """Only stage plaintext after every selected ciphertext object has arrived."""
    access = read_access(access_file, expected)
    key = bytes.fromhex(access["key"])
    require(not semantic or access["extraBytes"], "此凭证仅包含基础资料，请关闭语义检索。")
    data = Path(data).resolve()
    dest = destination(data, semantic)
    require(not os.path.lexists(dest), "此目录已有快速安装资料，请直接连接或重新选择。")
    cache = data / CACHE
    with transfer.exclusive_cache(cache):
        print("GLR_PHASE=核验加密资料清单", flush=True)
        transfer.download(access["base"], cache, [access["catalog"]], "核验加密资料清单", cached_only=cached_only)
        catalog = parse(decrypt(key, b"catalog", read_object(cache, access["catalog"])))
        available = validate_catalog(catalog, access)
        files = {name: available[name] for name in sorted(offline.members(semantic))}
        total = sum(record["seal"]["size_bytes"] for record in files.values())
        parts = [part for record in files.values() for part in record["chunks"]]
        print("GLR_PHASE=检查本机分块与可用空间", flush=True)
        transfer.download(access["base"], cache, parts, "核验本机缓存" if cached_only else "下载加密资料",
                          reserve=total, cached_only=cached_only)
        if download_only:
            return None
        print("GLR_PHASE=正在本机解密并核验资料", flush=True)
        stage = Path(tempfile.mkdtemp(dir=data, prefix=".quick-"))
        try:
            restore(cache, key, stage, files, total)
            stages = offline.layout(stage, semantic)
            offline.check_seals(stage, stages, semantic, {k: v["seal"] for k, v in files.items()})
            offline.write_settings(stage, dest, stages, semantic)
            offline.publish_directory(stage, dest)
        except (KeyError, TypeError, AttributeError, UnicodeError) as exc:
            raise ValueError("快速安装资料不完整或版本不受支持。") from exc
    return dest / "runtime-config.json"

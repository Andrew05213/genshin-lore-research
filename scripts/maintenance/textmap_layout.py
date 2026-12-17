"""Compile a file-level layout allowlist. Never export keys, values or per-row metadata."""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))
from genshin_lore.source_versions import PINS


def line_count(raw):
    """Prove that splitting on physical lines preserves every lexical JSON pair."""
    if not raw.startswith(b'{\n  "') or not raw.endswith(b'"\n}'):
        raise ValueError("unrecognized TextMap boundaries")
    text = raw.decode("utf-8")
    decoder = json.JSONDecoder()
    position = 4
    count = 0
    while True:
        key, end = decoder.raw_decode(text, position)
        if (type(key) is not str or not key.isascii() or not key.isdecimal()
                or end != position + len(key) + 2 or not text.startswith(': "', end)):
            raise ValueError("unrecognized TextMap key layout")
        value, end = decoder.raw_decode(text, end + 2)
        if type(value) is not str:
            raise ValueError("non-text TextMap value")
        count += 1
        if end == len(text) - 2:
            return count
        if not text.startswith(',\n  "', end):
            raise ValueError("unrecognized TextMap separator")
        position = end + 4


def compile_plan(source):
    commit, tree = PINS["7.2"]
    git = ["git", "-C", str(source)]
    if (subprocess.check_output([*git, "rev-parse", "HEAD", "HEAD^{tree}"], text=True).splitlines()
            != [commit, tree] or subprocess.check_output([*git, "status", "--porcelain", "--untracked-files=all"])):
        raise ValueError("clean 7.2 checkout required")
    entries = subprocess.check_output([*git, "ls-tree", "-rz", commit, "--", "TextMap"]).split(b"\0")
    counts = {}
    for entry in filter(None, entries):
        meta, name = entry.split(b"\t", 1)
        mode, kind, oid = meta.split()
        path = source / name.decode()
        if (mode != b"100644" or kind != b"blob" or path.suffix != ".json"
                or path.is_symlink() or not path.resolve().is_relative_to(source.resolve())):
            raise ValueError("unexpected TextMap tree entry")
        raw = path.read_bytes()
        blob = hashlib.sha1(b"blob %d\0" % len(raw))
        blob.update(raw)
        if blob.hexdigest() != oid.decode():
            raise ValueError("TextMap source drift")
        counts[hashlib.sha256(raw).hexdigest()] = line_count(raw)
    if len(counts) != 34 or sum(counts.values()) != 12_779_262:
        raise ValueError("unexpected TextMap scope")
    return {"contract": "decimal-key-single-line-v1", "commit": commit, "counts_by_sha256": counts}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    plan = compile_plan(args.source)
    with args.output.open("x", encoding="ascii", newline="\n") as stream:
        json.dump(plan, stream, sort_keys=True, indent=2)
        stream.write("\n")

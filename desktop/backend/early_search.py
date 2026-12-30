"""Read-only literal search of the two sealed CHS shards while setup runs."""
from __future__ import annotations

import hashlib
import io
import json
from pathlib import Path

from scripts import setup_project as setup


SHARDS = ("TextMap/TextMapCHS.json", "TextMap/TextMap_MediumCHS.json")
PAGE = 8


def _sources(data):
    root = data / f"AnimeGameData-{setup.INSTALL_REVISION}"
    version = setup.SOURCE_VERSION
    snapshot = f"anime-game-data:{version}:{setup.SOURCE}"
    scope = json.loads((setup.ROOT / f"manifests/m3-{version}-provider/input-contract-v1.json").read_bytes())
    layout = json.loads((setup.ROOT / f"recipes/textmap-layout-{version}.json").read_bytes())
    if (scope["source_snapshot"] != snapshot or scope["source_tree"] != setup.TREE
            or layout["commit"] != setup.SOURCE or layout["contract"] != "decimal-key-single-line-v1"):
        raise ValueError("Source manifest mismatch")
    for name in SHARDS:
        path = root / name
        seal = scope["textmap_sources"][name]
        if (path.is_symlink() or not path.resolve().is_relative_to(root.resolve())
                or path.stat().st_size != seal["size_bytes"]):
            raise ValueError("Unexpected TextMap file")
        raw = path.read_bytes()
        digest = hashlib.sha256(raw).hexdigest()
        if digest != seal["sha256"] or digest not in layout["counts_by_sha256"]:
            raise ValueError("TextMap checksum mismatch")
        # Search only the exact bytes just verified, never a second open.
        yield name, raw


def check(data: Path):
    for _ in _sources(data):
        pass


def search(data: Path, query: str, offset: int = 0):
    if (not isinstance(query, str) or not query.strip() or len(query) > 100
            or type(offset) is not int or offset < 0):
        raise ValueError("Invalid literal search")
    needle = query.encode("utf-8")
    hits = []
    more = False
    for name, raw in _sources(data):
        if more:
            continue  # Still verify both files before returning a page.
        stream = io.BytesIO(raw)
        next(stream)
        for ordinal, line in enumerate(stream):
            # The digest-qualified layout proves one decimal key per line.
            # Escaped values must be searched as decoded strings.
            if line == b"}":
                break
            token = line[line.index(b'": ', 3) + 3:].rstrip(b",\n")
            if needle not in token and b"\\" not in token:
                continue
            value = json.loads(token)
            pos = value.find(query)
            if pos < 0:
                continue
            if offset:
                offset -= 1
                continue
            if len(hits) == PAGE:
                more = True
                break
            key = line[3:line.index(b'"', 3)].decode("ascii")
            start, end = max(0, pos - 66), pos + len(query) + 96
            hits.append({
                "source": f"{name}  /@{ordinal}:{key}",
                "text": ("…" if start else "") + value[start:end] + ("…" if end < len(value) else ""),
            })
    return {"commit": setup.SOURCE, "hits": hits, "more": more}

"""Narrow Batch M3 R0 physical-occurrence scanner.

This module is deliberately independent from the historical M3 coverage
report.  It scans the five M0 source roots and stores only physical evidence:
source-file identities and one row for every top-level array element or object pair. It
does not infer a family, join files, or de-duplicate equal values.
"""

from __future__ import annotations

import hashlib
import io
import json
import os
import stat
import sqlite3
import tempfile
from collections import Counter, defaultdict
from functools import lru_cache
from pathlib import Path
from typing import Any, Iterator, Mapping, Sequence

from . import batch_space
from .platform_io import ordered_file_bytes
from .batch_release import (
    BatchReleaseError,
    assert_output_paths,
    create_private_staging,
    publish_absent,
)
from .batch_m0_baseline import (
    SOURCE_ROOTS,
    SOURCE_SNAPSHOT_ID,
)


SCHEMA_VERSION = "batch-m3-r0-physical-occurrence-v1"
COMPACT_SCHEMA_VERSION = "batch-m3-r0-physical-occurrence-storage-v2"
PARSER_BUILD_ID = "pb-batch-m3-r0-physical:v1"
INGEST_RUN_ID = "ir-batch-m3-r0-physical:v1"
SNAPSHOT_ID = SOURCE_SNAPSHOT_ID
COORDINATE_CONTRACT = "pair_ordinal_path_v1"
ARTIFACT_LIMIT_BYTES = 4 * 1024**3
PROJECT_SPACE_RESERVATION_BYTES = ARTIFACT_LIMIT_BYTES
OWNER = "batch-m3-r0-physical"
SOURCE_FILE_TABLE = "source_file"
PHYSICAL_OCCURRENCE_TABLE = "physical_occurrence"
METADATA_TABLE = "metadata"

# File identity is checked once per file, and every occurrence is checked
# against its exact file. Pin the view before reading the compact backing rows.
_COMPACT_VIEW = """CREATE VIEW physical_occurrence AS
        SELECT p.occurrence_id,p.source_file_id,s.snapshot_id,s.parser_build_id,
               s.ingest_run_id,p.ordinal,p.pointer,lower(hex(p.value_sha256_bytes)) AS value_sha256
        FROM physical_occurrence_data p JOIN source_file s USING(source_file_id)"""


class BatchM3PhysicalError(RuntimeError):
    """An R0 artifact cannot be safely built or verified."""


def _canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _sha256_bytes(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _path_sort_key(path: str) -> bytes:
    return path.encode("utf-8", "surrogateescape")


def _selected_roots(selected_roots: Sequence[str] | None) -> tuple[str, ...]:
    requested = tuple(SOURCE_ROOTS if selected_roots is None else selected_roots)
    if not requested:
        raise BatchM3PhysicalError("at least one fixed source root is required")
    if any(not isinstance(root, str) for root in requested):
        raise BatchM3PhysicalError("source roots must be strings")
    unknown = sorted(set(requested) - set(SOURCE_ROOTS))
    if unknown:
        raise BatchM3PhysicalError(f"source roots outside the fixed M0 boundary: {unknown}")
    if len(set(requested)) != len(requested):
        raise BatchM3PhysicalError("source roots must be unique")
    # Root order is part of the artifact's deterministic identity.  Accept a
    # caller's permutation, but canonicalize it after validating the exact
    # requested set so unknown/duplicate values cannot be silently dropped.
    return tuple(root for root in SOURCE_ROOTS if root in requested)


def _iter_source_files(source_root: Path, roots: Sequence[str]) -> Iterator[str]:
    """Return only relative names; do not retain a Path for every source file."""
    paths: list[str] = []
    for root in roots:
        root_path = source_root / root
        try:
            root_info = root_path.lstat()
        except OSError as exc:
            raise BatchM3PhysicalError(f"fixed source root is unavailable: {root}") from exc
        if not stat.S_ISDIR(root_info.st_mode) or root_path.is_junction():
            raise BatchM3PhysicalError(f"fixed source root is unavailable: {root}")
        pending = [(root_path, root)]
        while pending:
            directory, prefix = pending.pop()
            try:
                # On Windows DirEntry already carries the no-follow file
                # attributes. Do not issue a second OS query per regular file.
                with os.scandir(directory) as entries:
                    for entry in entries:
                        relative = prefix + "/" + entry.name
                        mode = entry.stat(follow_symlinks=False).st_mode
                        if stat.S_ISREG(mode):
                            paths.append(relative)
                        elif stat.S_ISDIR(mode):
                            child = directory / entry.name
                            if child.is_junction():
                                raise BatchM3PhysicalError(f"source tree contains a symlink directory: {child}")
                            pending.append((child, relative))
                        else:
                            raise BatchM3PhysicalError(f"source tree contains a non-regular file: {relative}")
            except OSError as exc:
                raise BatchM3PhysicalError(f"cannot inspect source directory: {directory}") from exc
    paths.sort(key=_path_sort_key)
    yield from paths


def _skip_json_ws(text: str, position: int) -> int:
    while position < len(text) and text[position] in " \t\r\n":
        position += 1
    return position


class _R0JsonParseError(ValueError):
    """A malformed source JSON file, distinct from scanner/runtime failures."""


def _iter_top_level_lexical_occurrences(
    text: str, relative_path: str, file_row: dict[str, Any]
) -> Iterator[tuple[int, str, str]]:
    """Parse one top-level value at a time and yield its lexical evidence.

    The previous implementation first built an entire ``PairsObject`` tree,
    then parsed every top-level token again to recover exact lexical hashes.
    This scanner needs only top-level coordinates, so decode each token once,
    discard its value immediately, and retain just the current token/hash.
    """

    # Non-JSON constants remain rejected. Keep the standard integer decoder's
    # digit limit, matching both the former lexical scan and independent oracle.
    def reject_constant(value: str) -> Any:
        raise ValueError(f"non-JSON numeric constant: {value}")

    decoder = json.JSONDecoder(parse_constant=reject_constant)
    position = _skip_json_ws(text, 0)
    count = 0
    try:
        if position >= len(text):
            raise ValueError("JSON source is empty")
        opener = text[position]
        if opener == "[":
            file_row.update(parse_status="parsed_json", layout="top_level_array",
                            record_status="physical_top_level_occurrences_addressable")
            position += 1
            while True:
                position = _skip_json_ws(text, position)
                if position < len(text) and text[position] == "]":
                    if count:
                        raise ValueError("JSON array has a trailing comma")
                    position = _skip_json_ws(text, position + 1)
                    if position != len(text):
                        raise ValueError("JSON source has trailing bytes")
                    return
                start = position
                _value, end = decoder.raw_decode(text, position)
                pointer = f"/#{count}"
                digest = _sha256_bytes(text[start:end].encode("utf-8"))
                yield count, pointer, digest
                count += 1
                file_row["occurrence_count"] = count
                position = _skip_json_ws(text, end)
                if position >= len(text):
                    raise ValueError("JSON array is unterminated")
                if text[position] == ",":
                    position += 1
                    continue
                if text[position] == "]":
                    position = _skip_json_ws(text, position + 1)
                    if position != len(text):
                        raise ValueError("JSON source has trailing bytes")
                    return
                raise ValueError("JSON array delimiter is invalid")
        if opener == "{":
            file_row.update(parse_status="parsed_json", layout="top_level_object_pairs",
                            record_status=("physical_top_level_occurrences_addressable" if file_row["root"] == "TextMap"
                                           else "physical_members_addressable_record_semantics_unsupported"))
            position += 1
            while True:
                position = _skip_json_ws(text, position)
                if position < len(text) and text[position] == "}":
                    if count:
                        raise ValueError("JSON object has a trailing comma")
                    position = _skip_json_ws(text, position + 1)
                    if position != len(text):
                        raise ValueError("JSON source has trailing bytes")
                    return
                key_start = position
                key, key_end = decoder.raw_decode(text, position)
                if not isinstance(key, str):
                    raise ValueError("JSON object key is not a string")
                position = _skip_json_ws(text, key_end)
                if position >= len(text) or text[position] != ":":
                    raise ValueError("JSON object pair has no colon")
                position = _skip_json_ws(text, position + 1)
                _value, value_end = decoder.raw_decode(text, position)
                pointer = f"/@{count}:" + key.replace("~", "~0").replace("/", "~1").replace(":", "~2")
                digest = _sha256_bytes(text[key_start:value_end].encode("utf-8"))
                yield count, pointer, digest
                count += 1
                file_row["occurrence_count"] = count
                position = _skip_json_ws(text, value_end)
                if position >= len(text):
                    raise ValueError("JSON object is unterminated")
                if text[position] == ",":
                    position += 1
                    continue
                if text[position] == "}":
                    position = _skip_json_ws(text, position + 1)
                    if position != len(text):
                        raise ValueError("JSON source has trailing bytes")
                    return
                raise ValueError("JSON object delimiter is invalid")
        _value, end = decoder.raw_decode(text, position)
        if _skip_json_ws(text, end) != len(text):
            raise ValueError("JSON source has trailing bytes")
        file_row.update(parse_status="parsed_json", layout="top_level_scalar",
                        record_status="unsupported_record_layout", occurrence_count=0)
    except (UnicodeError, ValueError, RecursionError) as exc:
        file_row.update(parse_status="unparsed_container",
                        layout="empty_json_container" if not file_row["size_bytes"] else "json_parse_failed",
                        record_status="unparsed_container", occurrence_count=0)
        raise _R0JsonParseError(f"cannot parse JSON source: {relative_path}") from exc


def _source_contents(root: Path, roots: Sequence[str], exclude: Path | None = None):
    names = _iter_source_files(root, roots)
    if exclude is not None and exclude.is_relative_to(root):
        names = (name for name in names if root / name != exclude)
    try:
        yield from ordered_file_bytes(root, names)
    except (OSError, UnicodeError) as exc:
        raise BatchM3PhysicalError(f"cannot read source file: {exc}") from exc


@lru_cache(maxsize=1)
def _line_layouts():
    from .source_versions import PINS
    recipes = Path(__file__).resolve().parents[2] / "recipes"
    counts = {}
    for version in ("7.2", "7.3"):
        path = recipes / f"textmap-layout-{version}.json"
        if not path.exists():
            continue
        plan = json.loads(path.read_bytes())
        if plan["contract"] != "decimal-key-single-line-v1" or plan["commit"] != PINS[version][0]:
            raise BatchM3PhysicalError("unexpected TextMap layout contract")
        for digest, count in plan["counts_by_sha256"].items():
            if type(count) is not int or count < 1 or counts.setdefault(digest, count) != count:
                raise BatchM3PhysicalError("inconsistent TextMap layout count")
    return counts


def _line_occurrences(raw, count, file_row):
    # The release recipe proves only the grammar of these exact file bytes.
    # Hash every local token including quotes, escapes and interior spaces.
    # The independent source oracle still parses all keys and values anew.
    stream = io.BytesIO(raw)
    if stream.readline() != b"{\n":
        raise BatchM3PhysicalError("TextMap layout prefix mismatch")
    for ordinal in range(count):
        line = stream.readline()
        ending = b'"\n' if ordinal + 1 == count else b'",\n'
        if not line.startswith(b'  "') or not line.endswith(ending):
            raise BatchM3PhysicalError("TextMap layout row mismatch")
        end = line.find(b'": "', 3)
        key = line[3:end]
        if end < 0 or not key.isdigit():
            raise BatchM3PhysicalError("TextMap layout key mismatch")
        token = line[2:-1] if ordinal + 1 == count else line[2:-2]
        yield {"ordinal": ordinal, "pointer": f"/@{ordinal}:" + key.decode("ascii"),
               "value_sha256": _sha256_bytes(token)}
    if stream.read(2) != b"}":
        raise BatchM3PhysicalError("TextMap layout count mismatch")
    file_row.update(parse_status="parsed_json", layout="top_level_object_pairs",
                    record_status="physical_top_level_occurrences_addressable", occurrence_count=count)


def _scan_file(relative_path: str, path: Path, *, raw: bytes | None = None) -> tuple[dict[str, Any], Iterator[dict[str, Any]]]:
    if raw is None:
        try:
            raw = path.read_bytes()
        except (OSError, UnicodeError) as exc:
            raise BatchM3PhysicalError(f"cannot read source file: {relative_path}") from exc
    source_sha256 = _sha256_bytes(raw)
    root = relative_path.split("/", 1)[0]
    parse_status = "not_parsed_non_json"
    layout = "non_json"
    record_status = "unsupported_record_layout"
    text: str | None = None
    line_count = None
    if path.suffix.lower() == ".json":
        parse_status = "unparsed_container"
        layout = "empty_json_container" if not raw else "json_parse_failed"
        record_status = "unparsed_container"
        if root == "TextMap":
            line_count = _line_layouts().get(source_sha256)
        if line_count is None:
            try:
                text = raw.decode("utf-8-sig")
            except UnicodeDecodeError:
                text = None

    # Yield one occurrence at a time; never retain a full parsed tree or a
    # second list for a large TextMap.
    def occurrences() -> Iterator[dict[str, Any]]:
        # Unparsed/unsupported containers remain file-level evidence only;
        # never run the lexical iterator against malformed JSON.
        if text is None:
            return
        for ordinal, pointer, lexical_sha256 in _iter_top_level_lexical_occurrences(
            text, relative_path, file_row
        ):
            yield {"ordinal": ordinal, "pointer": pointer, "value_sha256": lexical_sha256}

    file_row = {
        "relative_path": relative_path,
        "root": root,
        "source_sha256": source_sha256,
        "size_bytes": len(raw),
        "parse_status": parse_status,
        "layout": layout,
        "record_status": record_status,
        "occurrence_count": 0,
    }
    if line_count is not None:
        return file_row, _line_occurrences(raw, line_count, file_row)
    return file_row, occurrences()


def _create_schema(connection: sqlite3.Connection, *, compact_storage: bool = False) -> None:
    connection.executescript(
        """
        PRAGMA page_size=65536;
        PRAGMA journal_mode=OFF;
        PRAGMA synchronous=OFF;
        PRAGMA locking_mode=EXCLUSIVE;
        PRAGMA temp_store=MEMORY;
        PRAGMA user_version=1;
        CREATE TABLE source_file (
            source_file_id INTEGER PRIMARY KEY,
            relative_path TEXT NOT NULL UNIQUE,
            root TEXT NOT NULL,
            source_sha256 TEXT NOT NULL,
            size_bytes INTEGER NOT NULL CHECK (size_bytes >= 0),
            snapshot_id TEXT NOT NULL,
            parser_build_id TEXT NOT NULL,
            ingest_run_id TEXT NOT NULL,
            parse_status TEXT NOT NULL,
            layout TEXT NOT NULL,
            record_status TEXT NOT NULL,
            occurrence_count INTEGER NOT NULL CHECK (occurrence_count >= 0)
        );
        CREATE TABLE physical_occurrence (
            occurrence_id INTEGER PRIMARY KEY,
            source_file_id INTEGER NOT NULL,
            snapshot_id TEXT NOT NULL,
            parser_build_id TEXT NOT NULL,
            ingest_run_id TEXT NOT NULL,
            ordinal INTEGER NOT NULL CHECK (ordinal >= 0),
            pointer TEXT NOT NULL,
            value_sha256 TEXT NOT NULL,
            FOREIGN KEY (source_file_id) REFERENCES source_file(source_file_id)
        );
        CREATE TABLE metadata (
            key TEXT PRIMARY KEY NOT NULL,
            value TEXT NOT NULL
        );
        """
    )
    if compact_storage:
        # File membership already carries these exact identities. Store it
        # once per file, without merging or dropping any physical occurrence.
        connection.executescript("""
        DROP TABLE physical_occurrence;
        PRAGMA user_version=2;
        CREATE TABLE physical_occurrence_data (
            occurrence_id INTEGER PRIMARY KEY,
            source_file_id INTEGER NOT NULL REFERENCES source_file(source_file_id),
            ordinal INTEGER NOT NULL CHECK(ordinal>=0),
            pointer TEXT NOT NULL,
            value_sha256_bytes BLOB NOT NULL
                CHECK(typeof(value_sha256_bytes)='blob' AND length(value_sha256_bytes)=32)
        );
        """)
        connection.execute(_COMPACT_VIEW)


def _put_metadata(connection: sqlite3.Connection, values: Mapping[str, Any]) -> None:
    connection.executemany(
        "INSERT OR REPLACE INTO metadata(key,value) VALUES (?,?)",
        ((str(key), _canonical_json(value)) for key, value in sorted(values.items())),
    )


def _artifact_root(temp_root: str | Path | None, invocation_id: str) -> Path:
    if temp_root is None:
        candidate = Path(tempfile.mkdtemp(prefix="batch-m3-r0-", dir=batch_space.temporary_root()))
    else:
        candidate = Path(temp_root).absolute()
    try:
        return batch_space.ensure_owned_tmp_root(candidate, owner=OWNER, invocation_id=invocation_id)
    except batch_space.SpaceGateError as exc:
        raise BatchM3PhysicalError(str(exc)) from exc


def _space_gate(
    repo_root: Path, owned_root: Path, invocation_id: str, *, reservation_bytes: int
) -> batch_space.ProjectSpaceGate:
    gate = batch_space.ProjectSpaceGate(
        repo_root,
        owned_tmp_roots=(owned_root,),
        accounting_tmp_roots=(owned_root,),
        cleanup_tmp_roots=(owned_root,),
        owner=OWNER,
        invocation_id=invocation_id,
        discovery_root="/tmp",
    )
    try:
        gate.check("m3-r0-physical-reservation", projected_bytes=reservation_bytes, cleanup=False)
    except batch_space.SpaceGateError as exc:
        raise BatchM3PhysicalError(str(exc)) from exc
    return gate


def _write_artifact(
    staging: Path,
    source_root: Path,
    roots: Sequence[str],
    *,
    snapshot_id: str,
    parser_build_id: str,
    ingest_run_id: str,
    artifact_limit_bytes: int,
    compact_storage: bool = False,
) -> dict[str, Any]:
    if staging.is_symlink() or (staging.exists() and not staging.is_file()):
        raise BatchM3PhysicalError(f"staging artifact must be a regular file: {staging}")
    if staging.exists() and staging.stat().st_size != 0:
        raise BatchM3PhysicalError(f"staging artifact must be empty: {staging}")
    staging.parent.mkdir(parents=True, exist_ok=True)
    connection: sqlite3.Connection | None = None
    files = 0
    file_bytes = 0
    record_denominator = 0
    occurrence_id = 0
    status_counts: Counter[str] = Counter()
    parse_counts: Counter[str] = Counter()
    layout_counts: Counter[str] = Counter()
    root_counts: dict[str, Counter[str]] = defaultdict(Counter)
    try:
        connection = sqlite3.connect(staging)
        connection.execute(f"PRAGMA max_page_count={artifact_limit_bytes // 65536}")
        _create_schema(connection, compact_storage=compact_storage)
        _put_metadata(connection, {
            "schema_version": COMPACT_SCHEMA_VERSION if compact_storage else SCHEMA_VERSION,
            "snapshot_id": snapshot_id,
            "parser_build_id": parser_build_id,
            "ingest_run_id": ingest_run_id,
            "coordinate_contract": COORDINATE_CONTRACT,
            "occurrence_hash_contract": "sha256(lexical_top_level_token_v1)",
            "source_roots": list(roots),
            "evidence_only": True,
            "corpus_complete": False,
            "product_accepted": False,
        })
        connection.commit()
        # Exclude the private staging inode before the reader opens any file.
        for relative_path, raw in _source_contents(source_root, roots, staging.absolute()):
            file_row, occurrence_rows = _scan_file(relative_path, source_root / relative_path, raw=raw)
            del raw
            files += 1
            file_id = files
            file_bytes += int(file_row["size_bytes"])
            connection.execute(
                "INSERT INTO source_file VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    file_id, file_row["relative_path"], file_row["root"], file_row["source_sha256"],
                    file_row["size_bytes"], snapshot_id, parser_build_id, ingest_run_id,
                    file_row["parse_status"], file_row["layout"], file_row["record_status"],
                    file_row["occurrence_count"],
                ),
            )
            occurrence_rows_inserted = 0
            occurrence_batch: list[tuple[Any, ...]] = []
            try:
                for item in occurrence_rows:
                    occurrence_id += 1
                    occurrence_rows_inserted += 1
                    occurrence_batch.append(
                        (occurrence_id, file_id, item["ordinal"], item["pointer"], bytes.fromhex(item["value_sha256"]))
                        if compact_storage else
                        (occurrence_id, file_id, snapshot_id, parser_build_id, ingest_run_id,
                         item["ordinal"], item["pointer"], item["value_sha256"])
                    )
                    if len(occurrence_batch) >= 4096:
                        connection.executemany(
                            "INSERT INTO physical_occurrence_data VALUES (?,?,?,?,?)" if compact_storage else
                            "INSERT INTO physical_occurrence VALUES (?,?,?,?,?,?,?,?)", occurrence_batch
                        )
                        occurrence_batch.clear()
                if occurrence_batch:
                    connection.executemany(
                        "INSERT INTO physical_occurrence_data VALUES (?,?,?,?,?)" if compact_storage else
                        "INSERT INTO physical_occurrence VALUES (?,?,?,?,?,?,?,?)", occurrence_batch
                    )
            except _R0JsonParseError:
                # A malformed late token must leave the same file-only evidence
                # as the historical whole-document parser, never a partial rowset.
                # Since this file's explicit occurrence IDs are a contiguous
                # suffix of the table, remove the emitted suffix by its PK range.
                if occurrence_rows_inserted:
                    first_id = occurrence_id - occurrence_rows_inserted + 1
                    table = "physical_occurrence_data" if compact_storage else "physical_occurrence"
                    connection.execute(
                        f"DELETE FROM {table} WHERE occurrence_id>=? AND occurrence_id<=?",
                        (first_id, occurrence_id),
                    )
                occurrence_id -= occurrence_rows_inserted
                occurrence_rows_inserted = 0
                occurrence_batch.clear()
            connection.execute(
                "UPDATE source_file SET parse_status=?,layout=?,record_status=?,occurrence_count=? WHERE source_file_id=?",
                (file_row["parse_status"], file_row["layout"], file_row["record_status"],
                 file_row["occurrence_count"], file_id),
            )
            if occurrence_rows_inserted != int(file_row["occurrence_count"]):
                raise BatchM3PhysicalError("R0 occurrence generator count mismatch")
            record_denominator += int(file_row["occurrence_count"])
            status_counts[file_row["record_status"]] += 1
            parse_counts[file_row["parse_status"]] += 1
            layout_counts[file_row["layout"]] += 1
            root_counts[file_row["root"]]["files"] += 1
            root_counts[file_row["root"]]["bytes"] += int(file_row["size_bytes"])
            root_counts[file_row["root"]]["records"] += int(file_row["occurrence_count"])
            if files % 256 == 0:
                connection.commit()
                if staging.stat().st_size > artifact_limit_bytes:
                    raise BatchM3PhysicalError("R0 artifact exceeds the explicit candidate limit")
        connection.commit()
        # The compact build is consumed by relative_path (already UNIQUE)
        # and by ordered scans of occurrence_id (already the rowid). Neither
        # consumer needs a second copy of all file/ordinal pairs.
        if not compact_storage:
            connection.execute("CREATE INDEX idx_source_file_relative_path ON source_file(relative_path)")
            connection.execute("CREATE INDEX idx_physical_occurrence_file_ordinal ON physical_occurrence(source_file_id,ordinal)")
        denominator = record_denominator
        dynamic = {
            "file_denominator": files,
            "file_bytes": file_bytes,
            "record_denominator": denominator,
            "record_numerator": occurrence_id,
            "coverage_percent": round(100.0 * occurrence_id / denominator, 6) if denominator else 100.0,
            "unsupported_counts": dict(sorted(status_counts.items())),
            "record_status_counts": dict(sorted(status_counts.items())),
            "parse_status_counts": dict(sorted(parse_counts.items())),
            "layout_counts": dict(sorted(layout_counts.items())),
            "root_counts": {root: dict(sorted(counts.items())) for root, counts in sorted(root_counts.items())},
        }
        _put_metadata(connection, dynamic)
        connection.commit()
    except sqlite3.Error as exc:
        raise BatchM3PhysicalError(f"R0 SQLite build failed: {exc}") from exc
    finally:
        if connection is not None:
            connection.close()
    if not staging.is_file() or staging.stat().st_size > artifact_limit_bytes:
        raise BatchM3PhysicalError("R0 artifact is missing or exceeds the explicit candidate limit")
    os.chmod(staging, 0o600)
    return dynamic


def _metadata(connection: sqlite3.Connection) -> dict[str, Any]:
    try:
        rows = connection.execute("SELECT key,value FROM metadata ORDER BY key").fetchall()
        return {str(key): json.loads(value) for key, value in rows}
    except (sqlite3.Error, TypeError, json.JSONDecodeError) as exc:
        raise BatchM3PhysicalError(f"invalid R0 metadata: {exc}") from exc


def summarize_r0_artifact(artifact_path: str | Path) -> dict[str, Any]:
    path = Path(artifact_path).absolute()
    if not path.is_file() or path.is_symlink():
        raise BatchM3PhysicalError(f"R0 artifact is unavailable: {path}")
    connection = sqlite3.connect(path.as_uri() + "?mode=ro&immutable=1", uri=True)
    try:
        connection.execute("PRAGMA query_only=ON")
        metadata = _metadata(connection)
        file_count, file_bytes = connection.execute(
            "SELECT COUNT(*),COALESCE(SUM(size_bytes),0) FROM source_file"
        ).fetchone()
        physical_table = ('physical_occurrence_data' if metadata.get('schema_version') == COMPACT_SCHEMA_VERSION
                          else PHYSICAL_OCCURRENCE_TABLE)
        record_count = connection.execute(f"SELECT COUNT(*) FROM {physical_table}").fetchone()[0]
        status_counts = dict(connection.execute(
            "SELECT record_status,COUNT(*) FROM source_file GROUP BY record_status ORDER BY record_status"
        ).fetchall())
        denominator = int(metadata.get("record_denominator", record_count))
        numerator = int(metadata.get("record_numerator", record_count))
        return {
            "status": "verified",
            "path": str(path),
            "artifact_size_bytes": path.stat().st_size,
            "artifact_sha256": _sha256_file(path),
            "snapshot_id": metadata.get("snapshot_id"),
            "parser_build_id": metadata.get("parser_build_id"),
            "ingest_run_id": metadata.get("ingest_run_id"),
            "file_denominator": int(file_count),
            "file_bytes": int(file_bytes),
            "record_denominator": denominator,
            "record_numerator": numerator,
            "coverage_percent": round(100.0 * numerator / denominator, 6) if denominator else 100.0,
            "unsupported_counts": status_counts,
            "metadata": metadata,
        }
    except sqlite3.Error as exc:
        raise BatchM3PhysicalError(f"R0 artifact query failed: {exc}") from exc
    finally:
        connection.close()


def verify_r0_artifact(
    artifact_path: str | Path,
    *,
    source_root: str | Path | None = None,
    selected_roots: Sequence[str] | None = None,
    snapshot_id: str = SNAPSHOT_ID,
    parser_build_id: str = PARSER_BUILD_ID,
    ingest_run_id: str = INGEST_RUN_ID,
    artifact_limit_bytes: int = ARTIFACT_LIMIT_BYTES,
) -> dict[str, Any]:
    """Verify metadata and occurrence closure, optionally against source bytes.

    Queries are streamed by source file and occurrence rather than fetched as a
    giant result set; this is important for a real TextMap object container.
    """

    path = Path(artifact_path).absolute()
    summary = summarize_r0_artifact(path)
    if path.stat().st_size > artifact_limit_bytes:
        raise BatchM3PhysicalError("R0 artifact exceeds the explicit candidate limit")
    connection = sqlite3.connect(path.as_uri() + "?mode=ro&immutable=1", uri=True)
    try:
        connection.execute("PRAGMA query_only=ON")
        table_names = {
            str(row[0]) for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
            )
        }
        metadata = _metadata(connection)
        compact = metadata.get('schema_version') == COMPACT_SCHEMA_VERSION
        physical_table = 'physical_occurrence_data' if compact else PHYSICAL_OCCURRENCE_TABLE
        if table_names != {SOURCE_FILE_TABLE, physical_table, METADATA_TABLE}:
            raise BatchM3PhysicalError("R0 table closure mismatch")
        if connection.execute('PRAGMA user_version').fetchone()[0] != (2 if compact else 1):
            raise BatchM3PhysicalError('R0 storage version mismatch')
        if compact:
            view = connection.execute(
                "SELECT sql FROM sqlite_master WHERE type='view' AND name='physical_occurrence'"
            ).fetchone()
            if not view or ' '.join(view[0].split()) != ' '.join(_COMPACT_VIEW.split()):
                raise BatchM3PhysicalError('R0 compact occurrence view mismatch')
            if connection.execute('PRAGMA foreign_key_check').fetchone() is not None:
                raise BatchM3PhysicalError('R0 compact source-file reference mismatch')
            if connection.execute('SELECT COUNT(*) FROM physical_occurrence_data').fetchone()[0] != summary['record_numerator']:
                raise BatchM3PhysicalError('R0 compact row closure mismatch')
        expected_metadata = {
            "schema_version": COMPACT_SCHEMA_VERSION if compact else SCHEMA_VERSION,
            "snapshot_id": snapshot_id,
            "parser_build_id": parser_build_id,
            "ingest_run_id": ingest_run_id,
            "coordinate_contract": COORDINATE_CONTRACT,
            "occurrence_hash_contract": "sha256(lexical_top_level_token_v1)",
            "evidence_only": True,
            "corpus_complete": False,
            "product_accepted": False,
        }
        for key, expected in expected_metadata.items():
            if metadata.get(key) != expected:
                raise BatchM3PhysicalError(f"R0 metadata mismatch for {key}")
        roots = _selected_roots(selected_roots if selected_roots is not None else metadata.get("source_roots"))
        if tuple(metadata.get("source_roots", ())) != roots:
            raise BatchM3PhysicalError("R0 source-root identity mismatch")
        file_cursor = connection.execute(
            "SELECT source_file_id,relative_path,root,source_sha256,size_bytes,snapshot_id,parser_build_id,ingest_run_id,parse_status,layout,record_status,occurrence_count FROM source_file ORDER BY source_file_id"
        )
        if compact:
            occurrence_cursor = connection.execute(
                "SELECT occurrence_id,source_file_id,ordinal,pointer,value_sha256_bytes "
                "FROM physical_occurrence_data ORDER BY occurrence_id"
            )
        else:
            occurrence_cursor = connection.execute(
                "SELECT occurrence_id,source_file_id,snapshot_id,parser_build_id,ingest_run_id,ordinal,pointer,value_sha256 FROM physical_occurrence ORDER BY occurrence_id"
            )
        next_occurrence = occurrence_cursor.fetchone()
        previous_path: str | None = None
        file_count = 0
        file_bytes = 0
        record_denominator = 0
        record_numerator = 0
        status_counts: Counter[str] = Counter()
        source_iter = None
        if source_root is not None:
            source_iter = _source_contents(Path(source_root).resolve(), roots)
        for row in file_cursor:
            file_count += 1
            file_id, relative_path, root, source_sha, size_bytes, row_snapshot, row_parser, row_run, parse_status, layout, record_status, occurrence_count = row
            if int(file_id) != file_count:
                raise BatchM3PhysicalError("R0 source-file IDs are not deterministic")
            if previous_path is not None and _path_sort_key(str(relative_path)) <= _path_sort_key(previous_path):
                raise BatchM3PhysicalError("R0 source-file order is not deterministic")
            previous_path = str(relative_path)
            if (row_snapshot, row_parser, row_run) != (snapshot_id, parser_build_id, ingest_run_id):
                raise BatchM3PhysicalError("R0 source-file identity mismatch")
            status_counts[str(record_status)] += 1
            file_bytes += int(size_bytes)
            record_denominator += int(occurrence_count)
            expected_occurrences = None
            if source_iter is not None:
                try:
                    expected_relative, raw = next(source_iter)
                except StopIteration as exc:
                    raise BatchM3PhysicalError("R0 source-file reconstruction is shorter than artifact") from exc
                expected_file, expected_occurrences = _scan_file(expected_relative, Path(expected_relative), raw=raw)
                del raw
            seen_for_file = 0
            while next_occurrence is not None and next_occurrence[1] == file_id:
                if compact:
                    occurrence_id, _file_id, ordinal, pointer, digest = next_occurrence
                    if not isinstance(digest, bytes) or len(digest) != 32:
                        raise BatchM3PhysicalError('R0 compact hash shape mismatch')
                    value_sha = digest.hex() if expected_occurrences is not None else None
                else:
                    occurrence_id, _file_id, occurrence_snapshot, occurrence_parser, occurrence_run, ordinal, pointer, value_sha = next_occurrence
                    if (occurrence_snapshot, occurrence_parser, occurrence_run) != (snapshot_id, parser_build_id, ingest_run_id):
                        raise BatchM3PhysicalError("R0 occurrence identity mismatch")
                    if not isinstance(value_sha, str) or len(value_sha) != 64:
                        raise BatchM3PhysicalError("R0 occurrence coordinate/hash shape mismatch")
                if occurrence_id != record_numerator + 1:
                    raise BatchM3PhysicalError("R0 occurrence IDs are not deterministic")
                if ordinal != seen_for_file:
                    raise BatchM3PhysicalError(f"R0 occurrence ordinals are not contiguous: {relative_path}")
                if not isinstance(pointer, str):
                    raise BatchM3PhysicalError("R0 occurrence coordinate/hash shape mismatch")
                if expected_occurrences is not None:
                    try:
                        expected_item = next(expected_occurrences)
                    except StopIteration as exc:
                        raise BatchM3PhysicalError("R0 source occurrence reconstruction is shorter than artifact") from exc
                    except _R0JsonParseError as exc:
                        raise BatchM3PhysicalError("R0 source occurrence reconstruction has invalid JSON") from exc
                    if (expected_item["ordinal"], expected_item["pointer"], expected_item["value_sha256"]) != (ordinal, pointer, value_sha):
                        raise BatchM3PhysicalError("R0 physical occurrence reconstruction mismatch")
                seen_for_file += 1
                record_numerator += 1
                next_occurrence = occurrence_cursor.fetchone()
            if expected_occurrences is not None:
                expected_extra = False
                try:
                    for _expected_item in expected_occurrences:
                        expected_extra = True
                except StopIteration:
                    pass
                except _R0JsonParseError:
                    # The stream scanner marks a source with any malformed
                    # late token as a file-only unparsed container.
                    pass
                if expected_extra and expected_file["parse_status"] == "parsed_json":
                    raise BatchM3PhysicalError("R0 source occurrence reconstruction has extra rows")
                actual_file = {
                    "relative_path": relative_path, "root": root, "source_sha256": source_sha,
                    "size_bytes": int(size_bytes), "parse_status": parse_status, "layout": layout,
                    "record_status": record_status, "occurrence_count": int(occurrence_count),
                }
                if actual_file != expected_file:
                    raise BatchM3PhysicalError("R0 source-file reconstruction mismatch")
            if seen_for_file != int(occurrence_count):
                raise BatchM3PhysicalError(f"R0 source-file occurrence count mismatch: {relative_path}")
        if next_occurrence is not None:
            raise BatchM3PhysicalError("R0 physical occurrence references an unknown source file")
        if source_iter is not None:
            try:
                next(source_iter)
            except StopIteration:
                pass
            else:
                raise BatchM3PhysicalError("R0 source-file reconstruction has extra files")
        actual_statuses = dict(sorted(status_counts.items()))
        if int(metadata.get("file_denominator", -1)) != file_count or int(metadata.get("record_denominator", -1)) != record_denominator or int(metadata.get("record_numerator", -1)) != record_numerator:
            raise BatchM3PhysicalError("R0 metadata counts do not match rows")
        if metadata.get("unsupported_counts") != actual_statuses or metadata.get("record_status_counts") != actual_statuses:
            raise BatchM3PhysicalError("R0 unsupported counts do not match rows")
        if summary["file_denominator"] != file_count or summary["file_bytes"] != file_bytes:
            raise BatchM3PhysicalError("R0 summary counts do not match rows")
    except sqlite3.Error as exc:
        raise BatchM3PhysicalError(f"R0 verification query failed: {exc}") from exc
    finally:
        connection.close()
    return summary

def build_r0_artifact(
    source_root: str | Path,
    output_path: str | Path,
    *,
    repo_root: str | Path | None = None,
    selected_roots: Sequence[str] | None = None,
    source_roots: Sequence[str] | None = None,
    temp_root: str | Path | None = None,
    invocation_id: str | None = None,
    snapshot_id: str = SNAPSHOT_ID,
    parser_build_id: str = PARSER_BUILD_ID,
    ingest_run_id: str = INGEST_RUN_ID,
    artifact_limit_bytes: int = ARTIFACT_LIMIT_BYTES,
    compact_storage: bool = False,
) -> dict[str, Any]:
    """Build and publish a deterministic standalone R0 artifact.

    The scan is performed outside the final lock, but all output identity and
    target-absence checks are repeated by ``publish_absent`` under its stable
    sibling lock.  Source-bound verification completes on the same-directory
    private staging inode before the one atomic rename. R0 verification failures
    retain their staging or published artifact for diagnosis; no receipt is implied.
    """

    source = Path(source_root).resolve()
    output = Path(output_path).absolute()
    if type(compact_storage) is not bool:
        raise BatchM3PhysicalError('compact_storage must be a boolean')
    if artifact_limit_bytes < ARTIFACT_LIMIT_BYTES or artifact_limit_bytes % 65536:
        raise BatchM3PhysicalError("artifact limit must be at least the historical 4 GiB limit and page aligned")
    if selected_roots is not None and source_roots is not None and tuple(selected_roots) != tuple(source_roots):
        raise BatchM3PhysicalError("selected_roots and source_roots disagree")
    roots = _selected_roots(selected_roots if selected_roots is not None else source_roots)
    if not source.is_dir() or source.is_symlink():
        raise BatchM3PhysicalError(f"source root is unavailable: {source}")
    output.parent.mkdir(parents=True, exist_ok=True)
    invocation = invocation_id or batch_space.new_invocation_id()
    owned = _artifact_root(temp_root, invocation)
    gate = _space_gate(
        Path(repo_root).resolve() if repo_root is not None else Path(__file__).resolve().parents[2],
        owned,
        invocation,
        reservation_bytes=artifact_limit_bytes,
    )
    # Preflight before any source scan. Failure leaves prior evidence intact.
    try:
        assert_output_paths(output, inputs=(("source", source),), target_must_be_absent=True)
    except BatchReleaseError as exc:
        raise BatchM3PhysicalError(str(exc)) from exc
    descriptor, staging = create_private_staging(
        output, prefix=f".{output.name}.{invocation}-"
    )
    os.close(descriptor)
    assert_output_paths(
        output, inputs=(("source", source),), staging=staging,
        target_must_be_absent=True,
    )
    dynamic = _write_artifact(
        staging, source, roots,
        snapshot_id=snapshot_id, parser_build_id=parser_build_id, ingest_run_id=ingest_run_id,
        artifact_limit_bytes=artifact_limit_bytes,
        compact_storage=compact_storage,
    )
    gate.check("m3-r0-physical-prepublish", projected_bytes=0, cleanup=False)
    # Verify exact source bytes on the private inode before atomic publication.
    verify_r0_artifact(
        staging, source_root=source, selected_roots=roots,
        snapshot_id=snapshot_id, parser_build_id=parser_build_id, ingest_run_id=ingest_run_id,
        artifact_limit_bytes=artifact_limit_bytes,
    )
    try:
        publish_absent(output, staging, inputs=(("source", source),))
    except BatchReleaseError as exc:
        raise BatchM3PhysicalError(str(exc)) from exc
    gate.check("m3-r0-physical-final", projected_bytes=0, cleanup=False)
    summary = verify_r0_artifact(
        output, selected_roots=roots, snapshot_id=snapshot_id,
        parser_build_id=parser_build_id, ingest_run_id=ingest_run_id,
        artifact_limit_bytes=artifact_limit_bytes,
    )
    summary.update({
        "dynamic": dynamic,
        "selected_roots": list(roots),
        "space": gate.report(),
        "invocation_id": invocation,
        "owned_temp_root": str(owned),
    })
    return summary


# Friendly aliases for callers that use the shorter verifier/summary names.
build_physical_artifact = build_r0_artifact
verify_artifact = verify_r0_artifact
summarize_artifact = summarize_r0_artifact


__all__ = [
    "ARTIFACT_LIMIT_BYTES", "BatchM3PhysicalError", "COORDINATE_CONTRACT",
    "INGEST_RUN_ID", "PARSER_BUILD_ID", "PROJECT_SPACE_RESERVATION_BYTES",
    "SCHEMA_VERSION", "SNAPSHOT_ID", "SOURCE_ROOTS", "build_physical_artifact",
    "COMPACT_SCHEMA_VERSION",
    "build_r0_artifact", "summarize_artifact", "summarize_r0_artifact",
    "verify_artifact", "verify_r0_artifact",
]

"""R0's one-pass lexical scanner preserves exact physical coordinates."""
import gc
import hashlib
import json

import pytest

from genshin_lore import batch_m3_physical as scanner
from genshin_lore.batch_m0_baseline import PairsObject, coordinate_text, parse_json_physical
from scripts.maintenance.textmap_layout import line_count


def test_precomputed_layout_binds_bytes_and_keeps_duplicate_keys(tmp_path, monkeypatch):
    raw = '{\n  "7": "合成样例",\n  "7": "quote \\" and \\u00e9\\n"\n}'.encode()
    digest = hashlib.sha256(raw).hexdigest()
    def scan(data):
        file, rows = scanner._scan_file("TextMap/a.json", tmp_path / 'a.json', raw=data)
        return file, list(rows)
    baseline = scan(raw)
    counts = {digest: line_count(raw)}
    assert counts[digest] == 2
    monkeypatch.setattr(scanner, "_line_layouts", lambda: counts)
    assert scan(raw) == baseline
    assert scan(raw.replace(b'"7"', b'"8"'))[1][0]['pointer'] == '/@0:8'
    counts[digest] += 1
    with pytest.raises(scanner.BatchM3PhysicalError, match="layout"):
        scan(raw)


@pytest.mark.parametrize('raw', [b'{}', b'{\n  "key": ""\n}', b'{\n  "1": "x", "2": "y"\n}',
                                 b'{\n  "1": 4\n}', b'{\n  "1": "x"\n}\n'])
def test_release_layout_rejects_unknown_grammar(raw):
    with pytest.raises(ValueError):
        line_count(raw)


def _skip_ws(text, position):
    while position < len(text) and text[position] in " \t\r\n":
        position += 1
    return position


def _legacy_occurrences(raw):
    """Test-only copy of the former tree parse plus lexical span scan."""
    parsed = parse_json_physical(raw)
    text = raw.decode("utf-8-sig")
    decoder = json.JSONDecoder()
    position = _skip_ws(text, 0)
    rows = []
    if isinstance(parsed, list):
        position += 1
        for ordinal, _item in enumerate(parsed):
            position = _skip_ws(text, position)
            start = position
            _value, position = decoder.raw_decode(text, position)
            rows.append((ordinal, coordinate_text((("array", ordinal, None),)),
                         hashlib.sha256(text[start:position].encode("utf-8")).hexdigest()))
            position = _skip_ws(text, position)
            if position < len(text) and text[position] == ",":
                position += 1
    elif isinstance(parsed, PairsObject):
        position += 1
        for ordinal, (key, _item) in enumerate(parsed.pairs):
            position = _skip_ws(text, position)
            start = position
            _key, key_end = decoder.raw_decode(text, position)
            position = _skip_ws(text, key_end)
            position = _skip_ws(text, position + 1)
            _value, position = decoder.raw_decode(text, position)
            rows.append((ordinal, coordinate_text((("pair", ordinal, key),)),
                         hashlib.sha256(text[start:position].encode("utf-8")).hexdigest()))
            position = _skip_ws(text, position)
            if position < len(text) and text[position] == ",":
                position += 1
    return rows


@pytest.mark.parametrize(
    "relative,raw,expected",
    [
        (
            "BinOutput/array.json",
            b'[{"x":1.00,"x":1e+03}, 1e03, "\\u00e9"]',
            [
                (0, "/#0", b'{"x":1.00,"x":1e+03}'),
                (1, "/#1", b"1e03"),
                (2, "/#2", b'"\\u00e9"'),
            ],
        ),
        (
            "TextMap/pairs.json",
            b'{"7" :  "first", "7":"second"}',
            [
                (0, "/@0:7", b'"7" :  "first"'),
                (1, "/@1:7", b'"7":"second"'),
            ],
        ),
    ],
)
def test_scan_stream_preserves_duplicate_pairs_numeric_lexemes_and_token_bytes(
    tmp_path, relative, raw, expected
):
    path = tmp_path / "source.json"
    path.write_bytes(raw)
    file_row, rows = scanner._scan_file(relative, path)
    observed = list(rows)
    assert file_row["parse_status"] == "parsed_json"
    assert file_row["occurrence_count"] == len(expected)
    assert observed == [
        {"ordinal": ordinal, "pointer": pointer,
         "value_sha256": hashlib.sha256(token).hexdigest()}
        for ordinal, pointer, token in expected
    ]


@pytest.mark.parametrize(
    "raw",
    [
        b"[1,2,]",  # late syntax failure after tokens were yielded
        b'[1, NaN]',  # constants remain rejected
        b'{"key":1} trailing',
        b"\xff",
    ],
)
def test_scan_malformed_json_is_file_only_and_rejects_partial_rows(tmp_path, raw):
    path = tmp_path / "malformed.json"
    path.write_bytes(raw)
    file_row, rows = scanner._scan_file("BinOutput/malformed.json", path)
    if raw != b"\xff":
        with pytest.raises(scanner._R0JsonParseError):
            list(rows)
    else:
        assert list(rows) == []
    assert file_row["parse_status"] == "unparsed_container"
    assert file_row["record_status"] == "unparsed_container"
    assert file_row["occurrence_count"] == 0


def test_scan_preserves_empty_and_scalar_layouts(tmp_path):
    empty = tmp_path / "empty.json"
    empty.write_bytes(b" [] \n")
    row, occurrences = scanner._scan_file("ExcelBinOutput/empty.json", empty)
    assert list(occurrences) == []
    assert (row["parse_status"], row["layout"], row["record_status"], row["occurrence_count"]) == (
        "parsed_json", "top_level_array", "physical_top_level_occurrences_addressable", 0
    )

    scalar = tmp_path / "scalar.json"
    scalar.write_bytes(b"123")
    row, occurrences = scanner._scan_file("BinOutput/scalar.json", scalar)
    assert list(occurrences) == []
    assert (row["parse_status"], row["layout"], row["record_status"], row["occurrence_count"]) == (
        "parsed_json", "top_level_scalar", "unsupported_record_layout", 0
    )


@pytest.mark.parametrize(
    "raw",
    [
        b'\xef\xbb\xbf [ {"path":"a/b~c:d", "text":"\\u539f\xe7\x94\xbb"}, 1.00, 1e+03 ]\r\n',
        b'{"a\\/b":"slash", "a~1":"tilde", "a:2":"colon", "a:2":"duplicate"}',
        b'["\\ud83d\\ude00", {"nested":[true,false,null]}]',
        b"[" + b"[" * 700 + b"0" + b"]" * 700 + b"]",
        b"[" + b"[" * 1100 + b"0" + b"]" * 1100 + b"]",
        b"[" + b"9" * 5000 + b"]",  # match the independent decoder's int digit guard
        b"[NaN]",
        b"[1,\v2]",
    ],
)
def test_scan_matches_legacy_edge_case_interpretation(tmp_path, raw):
    path = tmp_path / "edge.json"
    path.write_bytes(raw)
    try:
        legacy = _legacy_occurrences(raw)
    except (UnicodeError, ValueError, RecursionError):
        legacy = None

    file_row, occurrence_stream = scanner._scan_file("TextMap/edge.json", path)
    try:
        observed = [
            (row["ordinal"], row["pointer"], row["value_sha256"])
            for row in occurrence_stream
        ]
    except scanner._R0JsonParseError:
        observed = None
    assert observed == legacy
    if legacy is None:
        assert file_row["parse_status"] == "unparsed_container"
        assert file_row["occurrence_count"] == 0


@pytest.mark.parametrize("gc_enabled", [True, False])
@pytest.mark.parametrize("raw", [b"[1,2]", b"[1, nope]"])
def test_scan_does_not_change_caller_gc_state(tmp_path, gc_enabled, raw):
    path = tmp_path / "gc-state.json"
    path.write_bytes(raw)
    original_state = gc.isenabled()
    try:
        (gc.enable if gc_enabled else gc.disable)()
        before = gc.isenabled()
        _file, occurrences = scanner._scan_file("BinOutput/gc-state.json", path)
        try:
            list(occurrences)
        except scanner._R0JsonParseError:
            pass
        assert gc.isenabled() is before
    finally:
        (gc.enable if original_state else gc.disable)()


def test_scan_keeps_gc_state_when_scanner_raises_unexpectedly(tmp_path, monkeypatch):
    path = tmp_path / "unexpected.json"
    path.write_bytes(b"[1]")
    original_state = gc.isenabled()
    try:
        gc.disable()
        _file, occurrences = scanner._scan_file("BinOutput/unexpected.json", path)

        def fail(*_args):
            raise RuntimeError("synthetic scanner error")

        monkeypatch.setattr(scanner, "_iter_top_level_lexical_occurrences", fail)
        with pytest.raises(RuntimeError, match="synthetic scanner error"):
            list(occurrences)
        assert not gc.isenabled()
    finally:
        (gc.enable if original_state else gc.disable)()

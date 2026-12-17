"""Inference scheduling equivalence; synthetic text only, no speed assertions."""
import hashlib
import sqlite3
import sys
from types import SimpleNamespace

import numpy as np
import pytest

from scripts.builders import semantic


def test_selection_keeps_source_then_id_order_across_batches_without_query_indexes():
    db = sqlite3.connect(":memory:")
    db.row_factory = sqlite3.Row
    try:
        db.execute("CREATE TABLE research_text(id INTEGER PRIMARY KEY,source_key,owner_field,locale,raw_text)")
        db.executemany("INSERT INTO research_text VALUES(?,?,?,?,?)", (
            (i, "z" if i % 2 else "a", "body", "CHS", "相同正文") for i in range(1050)
        ))
        db.executemany("INSERT INTO research_text VALUES(?,?,?,?,?)", [
            (1050, "z", "other", "CHS", "字段不符"),
            (1051, "a", "other", "CHS", "通配字段"),
            (1052, "a", "body", "EN", "语言不符"),
            (1053, "a", "body", "CHS", "短"),
            (1054, "z", "body", "CHS", "support"),
            (1055, "q", "body", "CHS", "来源不符"),
        ])
        scope = {"source_fields": {"z": ["body"], "a": ["*"]}, "locale": "CHS", "minimum_characters": 2}
        assert [row["id"] for row in semantic.selected_rows(db, scope)] == [
            *range(0, 1050, 2), 1051, *range(1, 1050, 2),
        ]
    finally:
        db.close()


def vector(text):
    result = np.zeros(384, dtype=np.float32)
    result[hashlib.sha256(text.encode()).digest()[0]] = 1
    return result


@pytest.mark.parametrize('repeated', [False, True])
def test_length_batches_restore_all_source_ids_with_inference_reuse(repeated):
    inputs = ["合成" * ((i % 37 if repeated else i) + 1) for i in range(129)]
    original = inputs.copy()
    seen = []

    class Model:
        def embed(self, texts, batch_size):
            seen.extend(texts)
            return map(vector, texts)

    actual = np.empty((len(inputs), 384), dtype=np.float32)
    progress = []
    result = semantic.embed_windows(Model(), inputs, actual,
        progress=lambda *event: progress.append(event))
    assert inputs == original
    assert seen == sorted(dict.fromkeys(inputs), key=len)
    np.testing.assert_array_equal(actual, np.asarray([vector(text) for text in original]))
    unique = 37 if repeated else 129
    assert len(seen) == unique
    assert result == {'unique_inference_windows': unique,
                      'reused_occurrence_windows': len(inputs) - unique}
    assert progress == ([(0, 129, 37, 37)] if repeated else
                        [(0, 64, 64, 129), (1, 128, 128, 129), (2, 129, 129, 129)])


@pytest.mark.parametrize('bad', [np.zeros((2, 384)), np.full((2, 384), np.nan),
                                 np.full((2, 384), np.inf), np.ones((1, 384)),
                                 np.ones((2, 383))])
def test_scheduling_does_not_relax_vector_validation(bad):
    model = SimpleNamespace(embed=lambda *args, **kwargs: bad)
    with pytest.raises(ValueError):
        semantic.embed_windows(model, ['合成甲', '合成乙'], np.empty((2, 384)))


@pytest.mark.parametrize('platform,cpus,expected', [('linux', 1, 1), ('linux', 8, 4),
                                                  ('win32', 8, 2), ('darwin', 8, 2)])
def test_build_threads_leave_windows_default_unchanged(monkeypatch, platform, cpus, expected):
    monkeypatch.setattr(semantic, 'sys', SimpleNamespace(platform=platform))
    monkeypatch.setattr(semantic, 'os', SimpleNamespace(sched_getaffinity=lambda _: range(cpus)))
    assert semantic.default_embedding_threads() == expected


@pytest.mark.parametrize('threads', [0, -1, True, '4'])
def test_bad_thread_count_rejected_before_output(tmp_path, monkeypatch, threads):
    # Base CI intentionally has no model/ANN dependencies. Invalid arguments
    # must fail without constructing either optional implementation.
    monkeypatch.setitem(sys.modules, 'hnswlib', SimpleNamespace())
    monkeypatch.setitem(sys.modules, 'fastembed', SimpleNamespace(TextEmbedding=object))
    output = tmp_path/'absent'
    with pytest.raises(ValueError, match='positive integer'):
        semantic.build(tmp_path/'index', output, tmp_path/'cache', scope_path=tmp_path/'scope',
                       available_allocated_bytes=3_000_000_000, embedding_threads=threads)
    assert not output.exists()


@pytest.mark.parametrize('platform,threads,expected', [
    ('win32', 2, 32), ('win32', 4, 16), ('win32', 8, 16),
    ('linux', 8, 32), ('darwin', 8, 32),
])
def test_inference_batch_size_platform_and_thread_bounds(monkeypatch, platform, threads, expected):
    monkeypatch.setattr(semantic, 'sys', SimpleNamespace(platform=platform))
    assert semantic.inference_batch_size(threads) == expected


def test_smaller_batches_keep_original_physical_order_and_values():
    texts = [f'合成样本 {i % 51}' * (1 + i % 7) for i in range(180)]
    class Model:
        def embed(self, values, batch_size):
            return map(vector, values)
    baseline = np.empty((len(texts), 384), dtype=np.float32)
    candidate = np.empty_like(baseline)
    semantic.embed_windows(Model(), texts, baseline, batch_size=32)
    semantic.embed_windows(Model(), texts, candidate, batch_size=16)
    np.testing.assert_array_equal(candidate, baseline)

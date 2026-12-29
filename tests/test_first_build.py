"""Cold build optimizations retain the source and physical evidence contracts."""
from contextlib import closing
import hashlib
import os
from pathlib import Path
import sqlite3
import subprocess
from types import SimpleNamespace

import pytest

from scripts import build
from scripts.builders.research_dataset import apply_core_contracts
from genshin_lore import research_query, research_text_storage
from genshin_lore import research_index as index
from genshin_lore.research_text_storage import CompactIndex, IndexReader, TEXT_INDEXES, TEXT_SCHEMA
from genshin_lore.source_versions import qualified_blob_ids

ROOT = Path(__file__).resolve().parents[1]


def test_low_commit_defers_optional_inference_but_rechecks_before_next_worker(monkeypatch):
    memory = iter([build.PARALLEL_MIN_BYTES - 1, build.PARALLEL_MIN_BYTES, None])
    monkeypatch.setattr(build, 'available_memory', lambda: next(memory))
    job = SimpleNamespace()
    build.Rebuild.start_embeddings(job, None)
    assert not hasattr(job, 'pending_embeddings')
    assert build._parallel_memory_available()
    assert build._parallel_memory_available()


def test_compact_identity_index_serves_run_and_occurrence_and_keeps_source_separate():
    with closing(sqlite3.connect(':memory:')) as db:
        db.executescript(index.COMPACT_BASE_TABLES + index.COMPACT_CONTAINER_INDEXES)
        for n, source in enumerate(('one', 'two'), 1):
            index._container(db, n, source, 'a', ('f', 'c', 'parser', 'run'), 'row', 'kind',
                             'body', n, 'path', '/', 'sha', None)
        with pytest.raises(sqlite3.IntegrityError):
            index._container(db, 3, 'two', 'a', ('f', 'c', 'parser', 'run'), 'row', 'kind',
                             'body', 3, 'path', '/', 'sha', None)
        lookup = 'SELECT id FROM research_container WHERE evidence_run=? AND occurrence_id=?'
        assert set(db.execute(lookup, ('run', 'row'))) == {(1,), (2,)}
        plan = db.execute('EXPLAIN QUERY PLAN ' + lookup, ('run', 'row')).fetchall()
        assert any('evidence_run=? AND occurrence_id=?' in r[-1] for r in plan)


def test_source_fingerprint_requires_current_bytes_and_rejects_inflight_replacement(tmp_path, monkeypatch):
    path = tmp_path / 'db'
    raw = b'synthetic'
    path.write_bytes(raw)
    stat = path.stat()
    seal = {'size_bytes': len(raw), 'sha256': hashlib.sha256(raw).hexdigest()}
    qualify = research_query._source_fingerprint
    assert qualify('a', path, seal) == (
        stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns, seal['sha256'])
    assert qualify('a', None, seal) is None
    assert qualify('a', tmp_path / 'absent', seal) is None
    for suffix in ('-wal', '-shm', '-journal'):
        sidecar = tmp_path / ('db' + suffix)
        sidecar.touch()
        assert qualify('a', path, seal) is None
        sidecar.unlink()
    path.write_bytes(b'changed!!')
    os.utime(path, ns=(stat.st_atime_ns, stat.st_mtime_ns))
    assert qualify('a', path, seal) is None
    path.write_bytes(raw)

    def replace_while_hashing(file):
        actual = hashlib.sha256(file.read_bytes()).hexdigest()
        other = tmp_path / 'different'
        other.write_bytes(b'changed!!')
        os.utime(other, ns=(stat.st_atime_ns, file.stat().st_mtime_ns))
        other.replace(file)
        return actual

    monkeypatch.setattr(research_query, 'sha256_file', replace_while_hashing)
    assert qualify('a', path, seal) is None


def test_required_image_rechecked_after_other_hash_workers_finish(tmp_path):
    path = tmp_path / 'index'
    raw = b'synthetic index'
    path.write_bytes(raw)
    seal = {'size_bytes': len(raw), 'sha256': hashlib.sha256(raw).hexdigest()}
    stamp = research_query._source_fingerprint('index', path, seal)
    check = research_query._require_current_file
    check(path, stamp, 'index')
    with pytest.raises(research_query.ResearchUnavailable, match='identity mismatch'):
        check(path, None, 'index')
    sidecar = tmp_path / 'index-journal'
    sidecar.touch()
    with pytest.raises(research_query.ResearchUnavailable, match='identity mismatch'):
        check(path, stamp, 'index')
    sidecar.unlink()
    extra = tmp_path / 'replacement'
    extra.write_bytes(raw)
    extra.replace(path)
    with pytest.raises(research_query.ResearchUnavailable, match='identity mismatch'):
        check(path, stamp, 'index')
    path.unlink()
    with pytest.raises(research_query.ResearchUnavailable, match='absent'):
        check(path, stamp, 'index')


def test_windows_build_git_inherits_options_without_replacing_them(monkeypatch):
    env = {'GIT_CONFIG_COUNT':'1', 'GIT_CONFIG_KEY_0':'demo.local', 'GIT_CONFIG_VALUE_0':'true'}
    original = env.copy()
    monkeypatch.setattr(build, 'sys', SimpleNamespace(platform='linux'))
    build.configure_build_git(env)
    assert env == original
    monkeypatch.setattr(build, 'sys', SimpleNamespace(platform='win32'))
    build.configure_build_git(env)
    assert env['GIT_CONFIG_COUNT'] == '3'
    assert env['GIT_CONFIG_KEY_0'] == 'demo.local'
    assert env['GIT_CONFIG_KEY_1'] == 'core.preloadindex'
    assert env['GIT_CONFIG_VALUE_1'] == 'false'
    assert env['GIT_CONFIG_KEY_2'] == 'core.fscache'
    assert env['GIT_CONFIG_VALUE_2'] == 'true'
    assert env['GIT_OPTIONAL_LOCKS'] == '0'
    worker = env.copy()
    build.configure_build_git(worker)
    assert worker == env
    original['GIT_CONFIG_KEY_0'] = 'Core.FSCache'
    original['GIT_CONFIG_VALUE_0'] = 'false'
    explicit = original.copy()
    build.configure_build_git(explicit)
    assert explicit['GIT_CONFIG_COUNT'] == '1' and explicit['GIT_CONFIG_VALUE_0'] == 'false'


def test_status_still_observes_changes_between_git_processes(tmp_path, monkeypatch):
    monkeypatch.setattr(build, 'sys', SimpleNamespace(platform='win32'))
    env = os.environ.copy()
    build.configure_build_git(env)

    def git(*args):
        return subprocess.check_output(['git', '-C', str(tmp_path), *args], env=env)

    git('init')
    fixture = tmp_path / 'nested' / 'file.txt'
    fixture.parent.mkdir()
    fixture.write_bytes(b'first')
    (tmp_path/'two paths.txt').write_bytes(b'second')
    git('add', 'nested/file.txt', 'two paths.txt')
    git('-c', 'user.name=Test', '-c', 'user.email=test@example.invalid', 'commit', '-m', 'fixture')
    status = ('status', '--porcelain=v1', '--untracked-files=all')
    assert not git(*status)
    commit, tree = git('rev-parse', 'HEAD', 'HEAD^{tree}').decode().splitlines()
    names = ['two paths.txt', 'nested/file.txt']
    assert qualified_blob_ids(tmp_path, commit, tree, names) == {
        name: git('rev-parse', 'HEAD:' + name).decode().strip() for name in names}
    for pins in ((tree, tree), (commit, commit)):
        with pytest.raises(ValueError, match='commit/tree'):
            qualified_blob_ids(tmp_path, *pins, names)
    (fixture.parent/'new.txt').write_bytes(b'new')
    with pytest.raises(ValueError, match='dirty'):
        qualified_blob_ids(tmp_path, commit, tree, names)
    fixture.write_bytes(b'changed')
    assert git(*status).splitlines() == [b' M nested/file.txt', b'?? nested/new.txt']
    git('add', 'nested/file.txt')
    assert git(*status).splitlines() == [b'M  nested/file.txt', b'?? nested/new.txt']
    with pytest.raises(ValueError, match='dirty'):
        qualified_blob_ids(tmp_path, commit, tree, names)


@pytest.mark.parametrize('count', [0, 1, 3])
def test_provider_pin_rejects_missing_or_extra_blob_ids(tmp_path, monkeypatch, count):
    def incomplete(args, **kwargs):
        assert args[-4:] == ['HEAD', 'HEAD^{tree}', 'HEAD:a', 'HEAD:b']
        return 'head\ntree\n' + 'blob\n' * count

    monkeypatch.setattr(subprocess, 'check_output', incomplete)
    with pytest.raises(ValueError, match='blob count'):
        qualified_blob_ids(tmp_path, 'head', 'tree', ['b', 'a'])


def test_provider_identity_keys_survive_rowid_storage_and_keep_source_order_indexed():
    with closing(sqlite3.connect(':memory:')) as db:
        db.executescript((ROOT/'schemas/m3-7.1-provider-family-v1.sql').read_text())
        for table in ('v1_row', 'v2_row', 'v2_candidate'):
            identity = next(db.execute(f'PRAGMA table_info({table})'))
            assert identity[3] == identity[5] == 1  # explicit NOT NULL and PRIMARY KEY
            if table != 'v2_candidate':
                rows = db.execute(f'EXPLAIN QUERY PLAN SELECT * FROM {table} WHERE source_path=? '
                                  'ORDER BY source_ordinal', ('source',)).fetchall()
                assert any('SEARCH' in row[-1] for row in rows)
                assert not any('B-TREE' in row[-1] for row in rows)


def test_codex_subtree_and_candidate_reads_use_existing_unique_keys():
    with closing(sqlite3.connect(':memory:')) as db:
        db.executescript((ROOT/'schemas/codexquest-7.1-v1.sql').read_text())
        db.execute('PRAGMA foreign_keys=OFF')
        for n, pointer in enumerate(['/节/1', '/节/1/a', '/节/10/b', '/节/1/a/b', '/节/1/合成']):
            db.execute('INSERT INTO codex_text_slot VALUES(?,?,?,?,?,?,?,?,?)',
                       (str(n), 'root', pointer, 'test', '1', 'CHS', 'missing', 0, 'synthetic'))
        sql = ('SELECT source_pointer FROM codex_text_slot WHERE root_id=? AND locale=? '
               'AND source_pointer>=? AND source_pointer<? ORDER BY source_pointer,id')
        parameters = ('root', 'CHS', '/节/1/', '/节/10')
        assert [r[0] for r in db.execute(sql, parameters)] == ['/节/1/a', '/节/1/a/b', '/节/1/合成']
        for query, args in [(sql, parameters),
                            ('SELECT id FROM codex_text_candidate WHERE slot_id=? ORDER BY id', ('slot',))]:
            rows = db.execute('EXPLAIN QUERY PLAN ' + query, args).fetchall()
            assert any('SEARCH' in row[-1] for row in rows)


def test_quest_indexes_cover_context_without_duplicate_or_global_slot_scan():
    with closing(sqlite3.connect(':memory:')) as db:
        db.executescript((ROOT/'schemas/quest-talk-7.1-standalone-v1.sql').read_text())
        for table, keys in [('talk_node', ('container_id','ordinal')), ('text_slot', ('node_id','locale'))]:
            indexes = db.execute(f'PRAGMA index_list({table})').fetchall()
            matching = [r for r in indexes if tuple(c[2] for c in db.execute(
                f'PRAGMA index_info("{r[1]}")')) == keys]
            assert len(matching) == 1 and matching[0][2] == 1
        plan = db.execute("""EXPLAIN QUERY PLAN SELECT s.* FROM text_slot s JOIN talk_node n
              ON n.id=s.node_id WHERE s.locale='CHS' AND s.status IN ('resolved_main','resolved_medium')
              AND n.container_id=? ORDER BY n.container_id,n.ordinal,s.id""", ('parent',)).fetchall()
        assert not any('SCAN s' in r[-1] or 'SCAN n' in r[-1] for r in plan)


def test_compact_text_storage_preserves_full_row_and_fts_by_physical_id(tmp_path):
    image = tmp_path / 'index.sqlite'
    with closing(sqlite3.connect(':memory:')) as flat, closing(
        sqlite3.connect(image, factory=CompactIndex)
    ) as small:
        flat.executescript(index.SCHEMA)
        small.executescript(index.COMPACT_BASE_TABLES + TEXT_SCHEMA + index.RELATION_TABLES
                            + index.COMPACT_CONTAINER_INDEXES + TEXT_INDEXES + index.RELATION_INDEXES)
        identity = ('example', 'old', 'parser', 'run')
        for db in (flat, small):
            db.execute('PRAGMA foreign_keys=ON')
            db.execute("INSERT INTO source_artifact VALUES('sample','example','old','parser','run','a',0,'s')")
            index._container(db, 1, 'sample', 'a', identity, 'parent', 'kind', 'parent', 1, 'f', '/', 's', None)
            for n, child, ptr, path, blob in [(1, 'same', '/1', 'a', None), (2, 'other', '/x', 'a', None),
                                               (3, '3', '/3', 'b', 'blob'), (4, '4', '', 'b', None)]:
                index._text(db, n, 1, 'sample', 'adapter', identity, 'parent', 'child', child, 'body',
                            'same' if n == 1 else str(n), 'CHS', 'name', n, ptr, path, '/' + str(n),
                            'digest', blob, n, '合成的重复正文 abcdef')
            apply_core_contracts(db, 'sample', [{'parser_build_id':'parser', 'ingest_run_id':'run',
                                                 'provider_contract':'new'}])
            db.execute('INSERT INTO research_text_fts(rowid,raw_text) SELECT id,raw_text FROM research_text')
            db.execute("INSERT INTO research_text_fts(research_text_fts,rank) VALUES('integrity-check',1)")
            assert db.execute('SELECT rowid FROM research_text_fts WHERE research_text_fts MATCH ? '
                              'AND instr(raw_text,?)>0 ORDER BY rowid',
                              (research_text_storage.trigram_candidates('重复正文'), '重复正文')
                              ).fetchall() == [(1,), (2,), (3,), (4,)]
        assert small.execute('SELECT COUNT(*) FROM research_text_context').fetchone() == (3,)
        sql = 'SELECT * FROM research_text ORDER BY id'
        assert small.execute(sql).fetchall() == flat.execute(sql).fetchall()
        assert small.execute('SELECT DISTINCT evidence_contract FROM research_text').fetchall() == [('new',)]
        assert [r[1] for r in flat.execute('pragma table_info(research_text)')] == [
            r[1] for r in small.execute('pragma table_info(research_text)')]
        small.commit()
        with closing(sqlite3.connect(image, factory=IndexReader)) as reader:
            reader.compact = True
            queries = research_text_storage._FLAT_READS
            for query, args in zip(queries, [(1,), (1,), ('sample', 'abc', 0), ('sample', 'abc', 0)], strict=True):
                expected = flat.execute(query, args).fetchall()
                assert expected and reader.execute(query, args).fetchall() == expected
            # Hint text anywhere else, including inside an SQL literal, is data.
            assert reader.execute("SELECT ' INDEXED BY research_text_container'").fetchone() == (
                ' INDEXED BY research_text_container',)
            reader.compact = False
            with pytest.raises(sqlite3.OperationalError, match="no such index"):
                reader.execute(queries[0], (1,))
        small._contexts.clear()
        with pytest.raises(sqlite3.IntegrityError):
            index._text(small, 5, 1, 'sample', 'other', identity, 'parent', 'kind', 'fresh',
                        'body', 'same', 'EN', 'owner', 0, '/x', 'c', '/', 's', None, 0, 'different')
        # Same key in another source table remains a separate physical record.
        index._text(small, 5, 1, 'sample', 'adapter', identity, 'parent', 'child', 'same',
                    'other', 'same', 'EN', 'owner', 0, '/x', 'c', '/', 's', None, 0, 'different')
        assert small.execute("SELECT count(*) FROM research_text WHERE pk_value='same'").fetchone() == (2,)

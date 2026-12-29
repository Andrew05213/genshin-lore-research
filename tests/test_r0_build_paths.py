"""Exercise the real R0 path; synthetic Git pin probes are the only oracle stub."""
from contextlib import contextmanager
import json
from pathlib import Path
import sqlite3
import stat
from types import SimpleNamespace

import pytest

from scripts import build as driver
from scripts.validators import source_archive as oracle
from genshin_lore import batch_m3_physical as r0
from genshin_lore import batch_m3_inventory as facade
from genshin_lore import batch_space


@pytest.fixture
def real_job(tmp_path, monkeypatch):
    source=tmp_path/'source'
    payloads={'BinOutput/rows.json':b'[{"id":1},{"id":1}]',
              'ExcelBinOutput/empty.json':b'[]',
              'Readable/body.txt':b'synthetic body',
              'Subtitle/line.json':b'{"key":"synthetic subtitle"}',
              'TextMap/pairs.json':b'{"7":"synthetic first","7":"synthetic second"}'}
    for name,raw in payloads.items():
        p=source/name;p.parent.mkdir(parents=True,exist_ok=True);p.write_bytes(raw)
    system=tmp_path/'system-temp';system.mkdir()
    monkeypatch.setattr(batch_space,'os',SimpleNamespace(**{**vars(batch_space.os),'name':'nt'}))
    monkeypatch.setattr(batch_space.tempfile,'gettempdir',lambda:str(system))
    # Keep real quota accounting bounded to the synthetic project, not host data.
    code=tmp_path/'code';code.mkdir()
    monkeypatch.setattr(driver,'ROOT',code)
    job=object.__new__(driver.Rebuild)
    job.source=source;job.output=tmp_path/'output';job.output.mkdir();job.history=None
    checks=[]
    def git_pin(args, **kwargs):
        assert args[:3]==['git','-C',str(source)]
        if args[3:]==['rev-parse','HEAD','HEAD^{tree}']:
            return oracle.COMMIT+'\n'+oracle.TREE+'\n'
        assert args[3:]==['status','--porcelain']
        return b''
    # No real source checkout can have the synthetic fixture's bytes and the
    # game's pinned Git SHA. Source scans, row comparison and SQLite are real.
    monkeypatch.setattr(oracle,'subprocess',SimpleNamespace(check_output=git_pin))
    def independent(name, arguments, result):
        assert name=='validators/source_archive.py'
        monkeypatch.setattr('sys.argv',['source_archive',*map(str,arguments)])
        assert oracle.main()==0
        checks.append(result)
        return json.loads(Path(result).read_text())
    monkeypatch.setattr(driver,'script_verify',independent)
    return SimpleNamespace(job=job,system=system,checks=checks,code=code)


def test_actual_rebuild_r0_default_temp_and_independent_oracle(real_job):
    real_job.job.r0()
    directory=real_job.job.output/'r0'
    report=json.loads((directory/'build.json').read_text())
    checked=json.loads((directory/'verify.json').read_text())
    assert Path(report['owned_temp_root']).parent==real_job.system
    assert report['owned_temp_root'] in {row['path'] for row in report['space']['inventory']['roots']}
    assert (checked['file_count'],checked['occurrence_count'])==(5,5)
    assert checked['source_coordinate_equality'] and checked['artifact_unchanged_during_verify']
    assert real_job.checks and (directory/'verified.json').is_file()
    with sqlite3.connect(directory/'artifact.sqlite') as db:
        assert db.execute("SELECT count(*) FROM physical_occurrence p JOIN source_file s USING(source_file_id) WHERE s.root='TextMap'").fetchone()[0]==2


def test_late_malformed_json_rolls_back_partial_physical_rows(real_job):
    malformed = real_job.job.source/'BinOutput/late-invalid.json'
    malformed.write_bytes(b'[{"id":1},{"id":2}, nope]')
    real_job.job.r0()
    with sqlite3.connect(real_job.job.path('r0')) as db:
        file_row = db.execute(
            "SELECT parse_status,layout,record_status,occurrence_count "
            "FROM source_file WHERE relative_path=?", ('BinOutput/late-invalid.json',)
        ).fetchone()
        assert file_row == ('unparsed_container','json_parse_failed','unparsed_container',0)
        assert db.execute(
            "SELECT COUNT(*) FROM physical_occurrence WHERE source_file_id="
            "(SELECT source_file_id FROM source_file WHERE relative_path=?)",
            ('BinOutput/late-invalid.json',)
        ).fetchone()[0] == 0
    # The independent verifier completed during build and independently
    # classified this malformed file as file-only evidence.
    verified = json.loads((real_job.job.output/'r0/verify.json').read_text())
    assert verified['status'] == 'PASS'


@pytest.mark.parametrize('kind',['root','directory','file'])
def test_source_inventory_rejects_nonregular_or_junction_entries(real_job,monkeypatch,kind):
    import genshin_lore.batch_m3_physical as module
    if kind=='root':
        entry=real_job.job.source/'BinOutput'
        original=Path.is_junction
        monkeypatch.setattr(Path,'is_junction',lambda self: self==entry or original(self))
        expected='fixed source root is unavailable'
    elif kind=='directory':
        entry=real_job.job.source/'BinOutput/junction'
        entry.mkdir()
        original=Path.is_junction
        monkeypatch.setattr(Path,'is_junction',lambda self: self==entry or original(self))
        expected='symlink directory'
    else:
        entry=real_job.job.source/'BinOutput/not-regular.json'
        entry.write_text('[]',encoding='utf-8')
        original=module.os.scandir

        def link_stat(*, follow_symlinks):
            assert follow_symlinks is False
            return SimpleNamespace(st_mode=stat.S_IFLNK)

        @contextmanager
        def fake_scandir(path):
            with original(path) as children:
                yield (SimpleNamespace(name=child.name, stat=link_stat)
                       if Path(child.path)==entry else child for child in children)

        monkeypatch.setattr(module.os,'scandir',fake_scandir)
        expected='non-regular file'
    with pytest.raises(module.BatchM3PhysicalError,match=expected):
        list(module._iter_source_files(real_job.job.source,('BinOutput',)))
    with pytest.raises(SystemExit, match='fixed source root|junction|non-regular'):
        oracle.source_paths(real_job.job.source)


def test_source_inventory_uses_bytewise_order_and_propagates_directory_errors(real_job, monkeypatch):
    source = real_job.job.source
    directory = source/'BinOutput/rows'
    directory.mkdir()
    for name in ('Ω.json', '合成.json', 'A.json'):
        (directory/name).write_bytes(b'[]')
    expected = sorted((p.relative_to(source).as_posix() for p in source.rglob('*') if p.is_file()),
                      key=lambda name: name.encode())
    assert list(r0._iter_source_files(source, tuple(reversed(oracle.ROOTS)))) == expected
    assert oracle.source_paths(source) == expected
    original = r0.os.scandir

    def deny(path):
        if Path(path) == directory:
            raise PermissionError('synthetic unreadable directory')
        return original(path)

    monkeypatch.setattr(r0.os, 'scandir', deny)
    with pytest.raises(r0.BatchM3PhysicalError, match='cannot inspect'):
        list(r0._iter_source_files(source, oracle.ROOTS))
    with pytest.raises(SystemExit, match='cannot traverse'):
        oracle.source_paths(source)


@pytest.mark.parametrize('kind',['canonical','inventory'])
def test_real_r0_entries_share_system_temp_and_preserve_explicit_root(real_job,kind):
    custom=real_job.system.parent/'explicit';custom.mkdir()
    kwargs={'repo_root':real_job.code,'temp_root':custom}
    output=real_job.job.output/'explicit.sqlite'
    build=r0.build_r0_artifact if kind=='canonical' else facade.build_physical_artifact
    result=build(real_job.job.source,output,**kwargs)
    assert Path(result['owned_temp_root'])==custom
    assert output.is_file()


def test_inventory_omitted_artifact_uses_same_system_temp(real_job):
    result=facade.build_physical_artifact(real_job.job.source,repo_root=real_job.code)
    owned=Path(result['owned_temp_root'])
    assert owned.parent==real_job.system
    assert (owned/facade.PHYSICAL_ARTIFACT_NAME).is_file()


@pytest.mark.parametrize('phase',['prepublish','final'])
def test_failed_real_r0_preserves_database_and_never_creates_success(real_job,monkeypatch,phase):
    original=r0.verify_r0_artifact
    calls=[]
    def fail(path,**kwargs):
        result=original(path,**kwargs)
        calls.append(Path(path))
        if (phase=='prepublish' and len(calls)==1) or (phase=='final' and len(calls)==2):
            raise ValueError('synthetic independent check failure')
        return result
    monkeypatch.setattr(r0,'verify_r0_artifact',fail)
    with pytest.raises(ValueError,match='synthetic independent check failure'):
        real_job.job.r0()
    directory=real_job.job.output/'r0'
    assert calls[-1].is_file()
    assert not (directory/'verified.json').exists()
    assert list(directory.glob('failure-*.json'))


def test_real_r0_refuses_existing_output_and_preserves_bytes(real_job):
    path=real_job.job.path('r0');path.parent.mkdir();path.write_bytes(b'previous failure evidence')
    with pytest.raises(ValueError):real_job.job.r0()
    assert path.read_bytes()==b'previous failure evidence'


def test_canonical_builder_refuses_existing_output_without_overwrite(real_job):
    path=real_job.job.output/'existing.sqlite';path.write_bytes(b'original evidence')
    with pytest.raises(r0.BatchM3PhysicalError,match='target must be absent'):
        r0.build_r0_artifact(real_job.job.source,path,repo_root=real_job.code,
                             temp_root=real_job.system/'owned')
    assert path.read_bytes()==b'original evidence'


@pytest.mark.parametrize('suffix',['-wal','-shm','-journal'])
def test_real_r0_refuses_and_preserves_existing_sidecars(real_job,suffix):
    artifact=real_job.job.output/'direct.sqlite'
    sidecar=Path(str(artifact)+suffix);sidecar.write_bytes(b'previous diagnostic')
    with pytest.raises(r0.BatchM3PhysicalError,match='sidecar'):
        r0.build_r0_artifact(real_job.job.source,artifact,repo_root=real_job.code,
                             temp_root=real_job.system/'owned')
    assert sidecar.read_bytes()==b'previous diagnostic'
    assert not artifact.exists()


@pytest.mark.parametrize('suffix',['-wal','-shm','-journal'])
def test_failed_r0_retains_current_staging_and_sidecar(real_job,monkeypatch,suffix):
    original=r0.verify_r0_artifact
    retained=[]
    def fail(path,**kwargs):
        original(path,**kwargs)
        sidecar=Path(str(path)+suffix);sidecar.write_bytes(b'current failure diagnostic')
        retained.extend((Path(path),sidecar))
        raise ValueError('synthetic failure with sidecar')
    monkeypatch.setattr(r0,'verify_r0_artifact',fail)
    with pytest.raises(ValueError,match='synthetic failure with sidecar'):real_job.job.r0()
    assert all(p.is_file() for p in retained)
    assert retained[1].read_bytes()==b'current failure diagnostic'
    assert not real_job.job.path('r0').exists()
    assert not (real_job.job.output/'r0/verified.json').exists()


@pytest.mark.parametrize('mutation',['hash','omission'])
def test_actual_independent_r0_oracle_rejects_tampered_rows(real_job,monkeypatch,mutation):
    real_job.job.r0()
    artifact=real_job.job.path('r0')
    with sqlite3.connect(artifact) as db:
        if mutation=='hash':db.execute("UPDATE physical_occurrence_data SET value_sha256_bytes=? WHERE occurrence_id=1",(bytes(32),))
        else:db.execute('DELETE FROM physical_occurrence_data')
    report=real_job.job.output/'tamper-oracle.json'
    monkeypatch.setattr('sys.argv',['source_archive','--source',str(real_job.job.source),
        '--artifact',str(artifact),'--output',str(report)])
    with pytest.raises(SystemExit,match='occurrence (closure mismatch|shortage)'):
        oracle.main()
    assert not report.exists()
    with pytest.raises(ValueError,match='artifact drift'):real_job.job.dependency_inputs('r0')


@pytest.mark.parametrize('empty', [False, True])
def test_independent_r0_oracle_rejects_entire_source_file_omission(real_job, monkeypatch, empty):
    if empty:
        (real_job.job.source/'TextMap/zzz-empty.json').write_bytes(b'[]')
    real_job.job.r0()
    artifact = real_job.job.path('r0')
    with sqlite3.connect(artifact) as db:
        last = db.execute('SELECT max(source_file_id) FROM source_file').fetchone()[0]
        db.execute('DELETE FROM physical_occurrence_data WHERE source_file_id=?', (last,))
        db.execute('DELETE FROM source_file WHERE source_file_id=?', (last,))
        # Forged self-reported counts cannot define the source denominator.
        files = db.execute('SELECT count(*) FROM source_file').fetchone()[0]
        records = db.execute('SELECT count(*) FROM physical_occurrence').fetchone()[0]
        for key, count in [('file_denominator', files), ('record_denominator', records),
                           ('record_numerator', records)]:
            db.execute('UPDATE metadata SET value=? WHERE key=?', (json.dumps(count), key))
    output = real_job.job.output/'omission-oracle.json'
    monkeypatch.setattr('sys.argv', ['source_archive', '--source', str(real_job.job.source),
        '--artifact', str(artifact), '--output', str(output)])
    with pytest.raises(SystemExit, match='source file (set|closure) mismatch'):
        oracle.main()
    assert not output.exists()


@pytest.mark.parametrize('mutation', ['artifact', 'sidecar'])
def test_standalone_r0_oracle_rejects_changes_during_verification(real_job, monkeypatch, mutation):
    real_job.job.r0()
    artifact = real_job.job.path('r0')
    original = oracle.scan
    changed = []

    def drift(path, relative, *, raw):
        assert raw == path.read_bytes()
        expected = original(path, relative, raw=raw)
        if not changed:
            if mutation == 'artifact':
                with artifact.open('ab') as stream:
                    stream.write(b'synthetic drift')
            else:
                Path(str(artifact)+'-journal').write_bytes(b'synthetic journal')
            changed.append(True)
        return expected

    monkeypatch.setattr(oracle, 'scan', drift)
    output = real_job.job.output/'drift-oracle.json'
    monkeypatch.setattr('sys.argv', ['source_archive', '--source', str(real_job.job.source),
        '--artifact', str(artifact), '--output', str(output)])
    with pytest.raises(SystemExit, match='artifact changed|sidecars'):
        oracle.main()
    assert not output.exists()


def test_compact_storage_retains_every_logical_field_and_legacy_reader(real_job):
    legacy=real_job.job.output/'legacy.sqlite'
    r0.build_r0_artifact(real_job.job.source,legacy,repo_root=real_job.code,
        snapshot_id=oracle.SNAPSHOT,parser_build_id=oracle.PARSER,ingest_run_id=oracle.RUN)
    real_job.job.r0()
    compact=real_job.job.path('r0')
    with sqlite3.connect(legacy) as a, sqlite3.connect(compact) as b:
        for table,order in [('source_file','source_file_id'),('physical_occurrence','occurrence_id')]:
            assert a.execute(f'SELECT * FROM {table} ORDER BY {order}').fetchall()==b.execute(f'SELECT * FROM {table} ORDER BY {order}').fetchall()
        assert a.execute('PRAGMA user_version').fetchone()[0]==1
        assert b.execute('PRAGMA user_version').fetchone()[0]==2
        assert not b.execute("SELECT name FROM sqlite_master WHERE name IN "
                             "('idx_physical_occurrence_file_ordinal','idx_source_file_relative_path')").fetchall()
        assert b.execute('SELECT DISTINCT typeof(value_sha256_bytes),length(value_sha256_bytes) FROM physical_occurrence_data').fetchall()==[('blob',32)]
        with pytest.raises(sqlite3.IntegrityError):
            b.execute("INSERT INTO physical_occurrence_data VALUES(999,1,0,'/',?)",(bytes(31),))
    assert json.loads((real_job.job.output/'r0/build.json').read_text())['metadata']['schema_version']==r0.COMPACT_SCHEMA_VERSION


@pytest.mark.parametrize('mutation', [
    'DROP VIEW physical_occurrence; CREATE VIEW physical_occurrence AS SELECT 1 WHERE 0',
    'UPDATE physical_occurrence_data SET source_file_id=9999 WHERE occurrence_id=1',
    'UPDATE physical_occurrence_data SET ordinal=999 WHERE occurrence_id=1',
    "UPDATE physical_occurrence_data SET pointer=x'00' WHERE occurrence_id=1",
    "PRAGMA ignore_check_constraints=ON; UPDATE physical_occurrence_data "
    "SET value_sha256_bytes=printf('%032d',1) WHERE occurrence_id=1",
])
def test_compact_internal_verification_rejects_malformed_backing_rows(real_job, mutation):
    real_job.job.r0()
    artifact = real_job.job.path('r0')
    with sqlite3.connect(artifact) as db:
        db.executescript(mutation)
    with pytest.raises(r0.BatchM3PhysicalError):
        r0.verify_r0_artifact(artifact, snapshot_id=oracle.SNAPSHOT,
                              parser_build_id=oracle.PARSER, ingest_run_id=oracle.RUN)


@pytest.mark.parametrize('mutation',['orphan','hidden','file_binding'])
def test_compact_backing_tamper_cannot_hide_behind_read_view(real_job,monkeypatch,mutation):
    real_job.job.r0();artifact=real_job.job.path('r0')
    with sqlite3.connect(artifact) as db:
        if mutation=='orphan':
            db.execute("INSERT INTO physical_occurrence_data VALUES(999,999999,0,'/',?)",(bytes(32),))
        elif mutation=='hidden':
            db.execute('DROP VIEW physical_occurrence')
            db.execute('CREATE VIEW physical_occurrence AS SELECT p.occurrence_id,p.source_file_id,s.snapshot_id,s.parser_build_id,s.ingest_run_id,p.ordinal,p.pointer,lower(hex(p.value_sha256_bytes)) AS value_sha256 FROM physical_occurrence_data p JOIN source_file s USING(source_file_id) WHERE p.occurrence_id!=1')
        else:db.execute("UPDATE source_file SET parser_build_id='wrong' WHERE source_file_id=1")
    report=real_job.job.output/'compact-rejected.json'
    monkeypatch.setattr('sys.argv',['source_archive','--source',str(real_job.job.source),'--artifact',str(artifact),'--output',str(report)])
    with pytest.raises(SystemExit):oracle.main()
    assert not report.exists()

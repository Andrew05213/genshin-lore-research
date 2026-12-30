"""Failure and resume contracts use only generated fixture bytes."""
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys

import pytest

from scripts.build_support import require_success
from scripts.build import Rebuild, seal

ROOT = Path(__file__).resolve().parents[1]


def job(tmp_path):
    build = object.__new__(Rebuild)
    build.output = tmp_path/'output'
    build.output.mkdir()
    build.source = tmp_path/'source'
    build.history = None
    build.identity_root = tmp_path/'code'
    for directory, filename in [('src', 'parser.py'), ('scripts', 'verifier.py'),
                                ('manifests', 'scope.json'), ('schemas', 'contract.sql')]:
        path = build.identity_root/directory/filename
        path.parent.mkdir(parents=True)
        path.write_text('original fixture')
    return build


def builder(path):
    path.write_bytes(b'synthetic artifact')
    return {'artifact': seal(path)}


@pytest.mark.parametrize('result', [None, {}, [], {'counts': {}}, {'status': 'NOT_RUN'},
    {'status': 'SKIPPED'}, {'status': 'PARTIAL'}, {'status': 'UNKNOWN'},
    {'status': ''}, {'status': True}, {'status': 'PASS', 'verdict': 'FAIL'},
    {'status': 'PASS', 'verdict': 'PASS_PHYSICAL_PROJECTION'},
    {'status': 'PASS', 'partial': True}, {'verified': True},
    {'status': 'PASS', 'verified': False}, {'status': 'PASS', 'verified': 1},
    {'status': 'PASS', 'verified': 'true'}])
def test_non_success_never_creates_receipt(tmp_path, result):
    build = job(tmp_path)
    with pytest.raises(ValueError, match='rejected'):
        build.task('fixture', builder, lambda *_: result)
    assert not (build.output/'fixture/verified.json').exists()
    assert list((build.output/'fixture').glob('failure-*.json'))
    assert build.path('fixture').read_bytes() == b'synthetic artifact'


@pytest.mark.parametrize('result', [{'status': 'PASS'}, {'verdict': 'pass'},
    {'status': 'PASS', 'verdict': 'PASS'}, {'status': 'PASS_COMPLETE_SOURCE_ROWSETS'},
    {'verdict': 'PASS_PHYSICAL_PROJECTION', 'logical_relation_closure': False},
    {'status': 'PASS', 'verified': True, 'historical_exact_replacement': False}])
def test_actual_complete_verification_contracts_are_accepted(result):
    assert require_success(result)


def test_unchanged_stage_resumes_without_rerunning(tmp_path):
    build = job(tmp_path)
    build.task('fixture', builder, lambda *_: {'status': 'PASS'})
    build.task('fixture', lambda *_: pytest.fail('builder reran'),
               lambda *_: pytest.fail('verifier reran'))


def test_adaptive_resume_rechecks_original_index_schedule_and_all_seals(tmp_path):
    build = job(tmp_path)
    build.adaptive_jobs = True
    build.task('research_index', builder, lambda *_: {'status': 'PASS'},
               parameters={'index_jobs': 2, 'compact_index': False})

    def resume(compact=False):
        build.task('research_index', lambda *_: pytest.fail('builder reran'),
                   lambda *_: pytest.fail('verifier reran'),
                   parameters={'index_jobs': 1, 'compact_index': compact})

    resume()
    with pytest.raises(ValueError, match='identity mismatch'):
        resume(compact=True)
    build.adaptive_jobs = False
    with pytest.raises(ValueError, match='identity mismatch'):
        resume()
    build.adaptive_jobs = True
    invocation = build.output/'research_index/invocation.json'
    invocation.write_bytes(invocation.read_bytes() + b' ')
    with pytest.raises(ValueError, match='integrity drift'):
        resume()


@pytest.mark.parametrize('relative', ['src/parser.py', 'scripts/verifier.py',
    'manifests/scope.json', 'schemas/contract.sql'])
def test_implementation_or_scope_change_rejects_resume(tmp_path, relative):
    build = job(tmp_path)
    build.task('fixture', builder, lambda *_: {'status': 'PASS'})
    (build.identity_root/relative).write_text('changed fixture')
    with pytest.raises(ValueError, match='identity mismatch'):
        build.task('fixture', builder, lambda *_: {'status': 'PASS'})


def test_documentation_does_not_invalidate_stage(tmp_path):
    build = job(tmp_path)
    build.task('fixture', builder, lambda *_: {'status': 'PASS'})
    (build.identity_root/'README.md').write_text('documentation only')
    build.task('fixture', lambda *_: pytest.fail('rebuilt for docs'), lambda *_: None)


def test_environment_change_rejects_resume(tmp_path, monkeypatch):
    from scripts import build_support
    build = job(tmp_path)
    build.task('fixture', builder, lambda *_: {'status': 'PASS'})
    monkeypatch.setattr(build_support, 'environment_identity', lambda: {'sqlite': 'changed'})
    with pytest.raises(ValueError, match='identity mismatch'):
        build.task('fixture', builder, lambda *_: {'status': 'PASS'})


def test_runtime_dependency_contract_change_rejects_resume(tmp_path):
    build = job(tmp_path)
    requirements = build.identity_root/'requirements-build.txt'
    requirements.write_text('synthetic==1')
    build.task('fixture', builder, lambda *_: {'status': 'PASS'})
    requirements.write_text('synthetic==2')
    with pytest.raises(ValueError, match='identity mismatch'):
        build.task('fixture', builder, lambda *_: {'status': 'PASS'})


@pytest.mark.parametrize('record', ['build.json', 'verify.json', 'invocation.json', 'verified.json'])
@pytest.mark.parametrize('action', ['missing', 'corrupt', 'changed'])
def test_incomplete_or_modified_record_rejects_resume(tmp_path, record, action):
    build = job(tmp_path)
    build.task('fixture', builder, lambda *_: {'status': 'PASS'})
    path = build.output/'fixture'/record
    if action == 'missing':
        path.unlink()
    elif action == 'corrupt':
        path.write_text('{')
    else:
        value = json.loads(path.read_text())
        value['extra'] = 'changed'
        if record == 'verified.json':
            value['contract'] = 'legacy receipt'
        path.write_text(json.dumps(value))
    with pytest.raises(ValueError, match='resume rejected'):
        build.task('fixture', builder, lambda *_: {'status': 'PASS'})


def test_dependency_and_parameters_are_bound(tmp_path):
    build = job(tmp_path); dependency = tmp_path/'input.json'
    dependency.write_text('original binding')
    build.task('fixture', builder, lambda *_: {'status': 'PASS'},
               inputs=[dependency], parameters={'locale': 'CHS'})
    with pytest.raises(ValueError, match='identity mismatch'):
        build.task('fixture', builder, lambda *_: {'status': 'PASS'},
                   inputs=[dependency], parameters={'locale': 'EN'})
    dependency.write_text('changed binding')
    with pytest.raises(ValueError, match='identity mismatch'):
        build.task('fixture', builder, lambda *_: {'status': 'PASS'},
                   inputs=[dependency], parameters={'locale': 'CHS'})


def test_failed_stage_is_not_automatically_reverified(tmp_path):
    build = job(tmp_path)
    with pytest.raises(ValueError):
        build.task('fixture', builder, lambda *_: {'status': 'NOT_RUN'})
    with pytest.raises(ValueError, match='resume rejected'):
        build.task('fixture', lambda *_: pytest.fail('rebuilt failed stage'),
                   lambda *_: pytest.fail('reverified failed stage'))


def test_verifier_cannot_change_artifact(tmp_path):
    build = job(tmp_path)
    def mutate(path, report):
        path.write_bytes(b'mutated')
        return {'status': 'PASS'}
    with pytest.raises(ValueError, match='changed artifact'):
        build.task('fixture', builder, mutate)
    assert not (build.output/'fixture/verified.json').exists()


def r0_fixture(tmp_path, monkeypatch, **overrides):
    from types import SimpleNamespace
    from scripts import build as build_script
    build = job(tmp_path)

    def native_builder(source, path, **kwargs):
        assert not path.exists(), 'R0 builder reran over an existing artifact'
        path.write_bytes(b'synthetic R0 artifact')
        actual = seal(path)
        return {'status': 'verified', 'artifact_size_bytes': actual['size_bytes'],
                'artifact_sha256': actual['sha256'], 'snapshot_id': build_script.SNAPSHOT,
                **overrides}

    monkeypatch.setattr(build_script, 'module',
                        lambda _: SimpleNamespace(build_r0_artifact=native_builder))
    return build, build_script


def test_r0_native_report_is_adapted_verified_and_resumable(tmp_path, monkeypatch):
    build, script = r0_fixture(tmp_path, monkeypatch)
    calls = []

    def independent_verifier(name, arguments, result):
        assert name == 'validators/source_archive.py'
        assert Path(arguments[arguments.index('--artifact') + 1]) == build.path('r0')
        assert arguments[arguments.index('--source-version') + 1] == '7.1'
        calls.append(name)
        return {'status': 'PASS'}

    monkeypatch.setattr(script, 'script_verify', independent_verifier)
    build.r0()
    report = json.loads((build.output/'r0/build.json').read_text())
    assert report['status'] == 'verified'  # Builder status is not qualification.
    assert report['artifact'] == seal(build.path('r0'))
    assert report['artifact_size_bytes'] == report['artifact']['size_bytes']
    assert report['artifact_sha256'] == report['artifact']['sha256']
    assert (build.output/'r0/verified.json').is_file()
    monkeypatch.setattr(script, 'script_verify', lambda *_: pytest.fail('verifier reran'))
    build.r0()
    assert calls == ['validators/source_archive.py']


@pytest.mark.parametrize('wrong', [{'artifact_size_bytes': 0}, {'artifact_sha256': '0' * 64}])
def test_r0_native_seal_mismatch_still_rejects(tmp_path, monkeypatch, wrong):
    build, script = r0_fixture(tmp_path, monkeypatch, **wrong)
    monkeypatch.setattr(script, 'script_verify', lambda *_: pytest.fail('bad seal reached verifier'))
    with pytest.raises(ValueError, match='builder report artifact seal mismatch'):
        build.r0()
    assert not (build.output/'r0/verified.json').exists()
    assert list((build.output/'r0').glob('failure-*.json'))


def test_r0_builder_verified_status_cannot_replace_source_verification(tmp_path, monkeypatch):
    build, script = r0_fixture(tmp_path, monkeypatch)
    monkeypatch.setattr(script, 'script_verify', lambda *_: {'status': 'NOT_RUN'})
    with pytest.raises(ValueError, match='verification rejected'):
        build.r0()
    assert not (build.output/'r0/verified.json').exists()
    assert json.loads((build.output/'r0/verify.json').read_text())['status'] == 'NOT_RUN'


@pytest.mark.parametrize('optimized', [False, True])
def test_research_schema_validation_survives_python_optimization(optimized):
    code = """import sqlite3
from scripts.validators.research_index import verify_schema
db=sqlite3.connect(':memory:')
db.execute('CREATE TABLE incorrect(id)')
try:
    verify_schema(db)
except ValueError:
    print('REJECTED')
else:
    raise SystemExit('invalid schema accepted')
"""
    command = [sys.executable] + (['-O'] if optimized else []) + ['-c', code]
    result = subprocess.run(command, cwd=ROOT, env={**os.environ, 'PYTHONPATH': str(ROOT/'src')},
                            capture_output=True, text=True, timeout=20)
    assert result.returncode == 0, result.stderr
    assert 'REJECTED' in result.stdout

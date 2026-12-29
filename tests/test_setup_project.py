"""Installer orchestration uses synthetic paths only; never downloads game data."""

import hashlib
import os
from pathlib import Path
import subprocess
import sys
import tomllib
from types import SimpleNamespace

import pytest

from scripts import setup_project as setup


def test_bootstrap_picks_windows_parallelism_after_downloading_and_honors_manual_jobs(monkeypatch):
    monkeypatch.setattr(setup, 'sys', SimpleNamespace(platform='win32'))
    monkeypatch.setattr(setup, 'os', SimpleNamespace(cpu_count=lambda: 16))
    monkeypatch.setattr(setup, 'available_memory', lambda: 13 << 30)
    assert setup.build_options(None) == ['--jobs', 4, '--embedding-threads', 8, '--textmap-cache-mib', 1024]
    monkeypatch.setattr(setup, 'available_memory', lambda: 3 << 30)
    assert setup.build_options(None) == ['--jobs', 1, '--embedding-threads', 8, '--textmap-cache-mib', 0]
    assert setup.build_options(3) == ['--jobs', 3]
    monkeypatch.setattr(setup, 'sys', SimpleNamespace(platform='linux'))
    assert setup.build_options(None) == ['--jobs', 2]


def test_release_history_plan_contains_only_pinned_file_identities(tmp_path):
    plan = setup.history_plan(setup.ROOT)
    assert set(plan) == {'contract', 'commit', 'tree', 'source', 'files'}
    assert len(plan['files']) == 43
    assert all(set(entry) == {'blob', 'sha256'} for entry in plan['files'].values())
    plan['files']['../other'] = {}
    with pytest.raises(ValueError, match='sparse checkout plan'):
        setup.checkout(tmp_path / 'destination', setup.HISTORY, setup.HISTORY_TREE, history=plan)
    assert not (tmp_path / 'destination').exists()


def test_sparse_checkout_leaves_unrelated_files_out_and_rechecks_bytes(tmp_path, monkeypatch):
    repo = tmp_path / 'synthetic'
    repo.mkdir()
    def git(*args):
        return subprocess.check_output(['git', '-C', str(repo), *args], text=True).strip()
    git('init')
    git('config', 'uploadpack.allowFilter', 'true')
    name = 'TextMap/example.json'
    (repo / 'TextMap').mkdir()
    (repo / name).write_bytes(b'{}')
    (repo / 'other.json').write_bytes(b'[]')
    git('add', '.')
    git('-c', 'user.name=Test', '-c', 'user.email=test@example.invalid', '-c', 'commit.gpgsign=false',
        'commit', '-m', 'synthetic')
    commit, tree = git('rev-parse', 'HEAD'), git('rev-parse', 'HEAD^{tree}')
    plan = {'files': {name: {'blob': git('rev-parse', 'HEAD:' + name),
                             'sha256': hashlib.sha256(b'{}').hexdigest()}}}
    monkeypatch.setattr(setup, 'UPSTREAM', repo.as_uri())
    monkeypatch.setattr(setup, 'HISTORY', commit)
    monkeypatch.setattr(setup, 'HISTORY_TREE', tree)
    monkeypatch.setattr(setup, 'history_plan', lambda _: plan)
    target = tmp_path / 'history'
    setup.checkout(target, commit, tree, history=plan)
    assert (target / name).read_bytes() == b'{}' and not (target / 'other.json').exists()
    plan['files'][name]['sha256'] = '0' * 64
    with pytest.raises(ValueError, match='checksum mismatch'):
        setup.checkout(target, commit, tree, history=plan)
    assert (target / name).read_bytes() == b'{}'


def test_project_config_round_trip_backup_and_idempotence(tmp_path):
    root = tmp_path / '中文 project'
    config = root / '.codex' / 'config.toml'
    config.parent.mkdir(parents=True)
    original = b'# keep this comment\r\nmodel = "existing"\r\n[mcp_servers.other]\r\ncommand = "other"\r\n'
    config.write_bytes(original)
    python = root / '.venv' / 'Scripts' / 'python.exe'
    runtime = root / 'data' / 'rebuilt' / 'runtime-config.json'
    setup.configure_codex(root, python, runtime)
    result = config.read_bytes()
    assert result.startswith(original)
    parsed = tomllib.loads(result.decode())
    assert parsed['model'] == 'existing'
    assert parsed['mcp_servers']['other']['command'] == 'other'
    entry = parsed['mcp_servers'][setup.SERVER]
    assert entry['command'] == str(python)
    assert entry['args'] == [str(root / 'scripts' / 'serve_dialogue.py'), '--config', str(runtime)]
    assert entry['required'] is True
    assert next(config.parent.glob('*.bak')).read_bytes() == original
    setup.configure_codex(root, python, runtime)
    assert config.read_bytes() == result
    assert len(list(config.parent.glob('*.bak'))) == 1


@pytest.mark.parametrize('original', [
    b'[mcp_servers.genshin-lore-research71]\ncommand="existing"\n',
    b'broken = [',
])
def test_config_conflict_or_malformed_preserved(tmp_path, original):
    config = tmp_path / '.codex' / 'config.toml'
    config.parent.mkdir()
    config.write_bytes(original)
    with pytest.raises(ValueError):
        setup.configure_codex(tmp_path, Path('python.exe'), Path('runtime.json'))
    assert config.read_bytes() == original
    assert not list(config.parent.glob('*.bak'))


def test_windows_path_escaping_is_valid_toml(tmp_path):
    python = Path('C:\\Users\\名字\\repo space\\python.exe')
    path = setup.configure_codex(tmp_path, python, Path('D:\\data space\\runtime.json'))
    assert tomllib.loads(path.read_text())['mcp_servers'][setup.SERVER]['command'] == str(python)


@pytest.mark.parametrize('project_free,disk_free', [
    (setup.PEAK - 1, setup.PEAK * 2),
    (setup.PEAK * 2, setup.PEAK),
])
def test_capacity_does_not_substitute_disk_for_budget(monkeypatch, tmp_path, project_free, disk_free):
    from genshin_lore import batch_space, storage_policy
    local_limit = setup.PEAK * 3
    monkeypatch.setattr(storage_policy, 'PROJECT_HARD_LIMIT_BYTES', local_limit)
    monkeypatch.setattr(batch_space, 'broad_inventory', lambda _: SimpleNamespace(
        allocated_bytes=local_limit - project_free))
    monkeypatch.setattr(storage_policy.shutil, 'disk_usage', lambda _: SimpleNamespace(free=disk_free))
    with pytest.raises(ValueError, match='22 GB'):
        setup.headroom(tmp_path)


def test_finish_preserves_full_build_and_checks_before_config(monkeypatch, tmp_path):
    events = []
    monkeypatch.setattr(setup, 'checkout', lambda *args: events.append(('source', args)))
    monkeypatch.setattr(setup, 'headroom', lambda root: setup.PEAK)
    monkeypatch.setattr(setup, 'run', lambda args: events.append(('run', [str(a) for a in args])))
    monkeypatch.setattr(setup, 'configure_codex', lambda *args: events.append(('config', args)))
    setup.finish(tmp_path, Path('python.exe'), 1)
    commands = [args for kind, args in events if kind == 'run']
    build = next(args for args in commands if args[1].endswith('build.py'))
    assert build[build.index('--source-version') + 1] == '7.3'
    assert build[build.index('--source') + 1] == str(tmp_path / 'data' / 'AnimeGameData-7.3-v2')
    output = tmp_path / 'data' / 'rebuilt-7.3-v2'
    assert build[build.index('--output-root') + 1] == str(output)
    assert events[0] == ('source', (tmp_path / 'data' / 'AnimeGameData-7.3-v2',
        '660786898272e87b5c80560aa4b1e0f6b7cd908c',
        'e71f095c6d92fe8b4b29d9edccb725e946936f03'))
    assert build[build.index('--stage') + 1] == 'all'
    assert build[build.index('--jobs') + 1] == '1'
    assert '--model-cache' in build
    assert '--without-semantic' not in build
    assert '--compact-index' not in build
    assert commands[-2] == build
    assert commands[-1][1].endswith('check_dialogue.py')
    assert '--check-sources' in commands[-1]
    assert not Path(commands[-1][commands[-1].index('--source-cards') + 1]).exists()
    assert events[-1][0] == 'config'
    assert events[-1][1] == (tmp_path, Path('python.exe'), output / 'runtime-config.json')
    assert str(output / 'runtime-config.json') in commands[-1]


def test_dialogue_source_failure_closes_runtime_before_serving(monkeypatch, tmp_path, capsys):
    from scripts import serve_dialogue
    closed = []
    query = SimpleNamespace(close=lambda: closed.append(True))
    monkeypatch.setattr(serve_dialogue, 'open_query', lambda *args: query)
    monkeypatch.setattr(serve_dialogue, 'check', lambda q: {'status': 'NOT_RUN'})
    monkeypatch.setattr(sys, 'argv', ['serve_dialogue.py', '--config', str(tmp_path / 'local.json'),
                                     '--check-before-serve'])
    with pytest.raises(ValueError, match='source equivalence'):
        serve_dialogue.main()
    assert closed == [True] and not capsys.readouterr().out


def test_setup_removes_its_private_probe_cards_on_error(tmp_path):
    config = tmp_path / 'config.json'
    prior = tmp_path / 'source-cards'
    prior.mkdir()
    (prior / 'keep').write_bytes(b'prior')
    directories = []

    def failed(args):
        cards = Path(args[args.index('--source-cards') + 1])
        assert cards.is_dir() and not cards.samefile(prior)
        directories.append(cards)
        (cards / 'test').write_bytes(b'probe')
        raise subprocess.CalledProcessError(1, args)

    with pytest.raises(subprocess.CalledProcessError):
        setup.verify_runtime(tmp_path, Path('python'), config, failed)
    assert not directories[0].exists() and (prior / 'keep').read_bytes() == b'prior'


def test_installer_source_pin_matches_registered_73_contract():
    from genshin_lore.source_versions import PINS
    assert setup.SOURCE_VERSION == '7.3'
    assert (setup.SOURCE, setup.TREE) == PINS['7.3']


def test_73_finish_leaves_old_installation_bytes_untouched(monkeypatch, tmp_path):
    old_files = ['data/AnimeGameData/old-source.json', 'data/rebuilt/verified.json',
                 'data/rebuilt/runtime-config.json', 'data/AnimeGameData-7.2/old-source.json',
                 'data/rebuilt-7.2/verified.json', 'data/rebuilt-7.2/runtime-config.json',
                 'data/AnimeGameData-7.3/old-source.json', 'data/rebuilt-7.3/verified.json',
                 'data/rebuilt-7.3/runtime-config.json']
    original = b'private synthetic old installation\r\n'
    for name in old_files:
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(original)
    monkeypatch.setattr(setup, 'headroom', lambda _: setup.PEAK)
    def checkout(path, *args):
        assert path not in {(tmp_path / name).parent for name in old_files}
    monkeypatch.setattr(setup, 'checkout', checkout)
    monkeypatch.setattr(setup, 'run', lambda args: None)
    # An existing 7.1 MCP binding is preserved instead of silently switched.
    old_config = setup.configure_codex(tmp_path, Path('python.exe'),
                                      tmp_path / 'data/rebuilt/runtime-config.json')
    config_bytes = old_config.read_bytes()
    with pytest.raises(ValueError, match='Existing MCP entry differs'):
        setup.finish(tmp_path, Path('python.exe'), 1)
    assert old_config.read_bytes() == config_bytes
    assert not list(old_config.parent.glob('*.bak'))
    assert all((tmp_path / name).read_bytes() == original for name in old_files)


@pytest.mark.parametrize('invalid', ['commit', 'tree', 'dirty'])
def test_73_source_rejection_stops_before_model_build_and_config(monkeypatch, tmp_path, invalid):
    source = tmp_path / 'data/AnimeGameData-7.3-v2'
    source.mkdir(parents=True)
    monkeypatch.setattr(setup, 'headroom', lambda _: setup.PEAK)
    def run(args, *, capture=False):
        assert args[0] == 'git', 'source rejection must precede model/build/check commands'
        if args[-1] == '--show-toplevel':
            return str(source)
        if args[-1] == 'HEAD':
            return '9587d1afbd9ab0419cdd00dc05ecd114b9e3fe99' if invalid == 'commit' else setup.SOURCE
        if args[-1] == '--untracked-files=all':
            return ' M synthetic.json' if invalid == 'dirty' else ''
        if args[-1] == 'HEAD^{tree}':
            return 'wrong-tree' if invalid == 'tree' else setup.TREE
        pytest.fail(str(args))
    monkeypatch.setattr(setup, 'run', run)
    monkeypatch.setattr(setup, 'configure_codex', lambda *args: pytest.fail('registered rejected source'))
    with pytest.raises(ValueError, match='Pinned source differs|Dirty source|Source tree differs'):
        setup.finish(tmp_path, Path('python.exe'), 1)
    assert not (tmp_path / 'data/rebuilt-7.3-v2').exists()


@pytest.mark.parametrize('failed_script', ['fetch_semantic_model.py', 'build.py', 'check_dialogue.py'])
def test_failure_never_registers_mcp(monkeypatch, tmp_path, failed_script):
    monkeypatch.setattr(setup, 'checkout', lambda *args: None)
    monkeypatch.setattr(setup, 'headroom', lambda _: setup.PEAK)
    def run(args):
        if Path(args[1]).name == failed_script:
            raise subprocess.CalledProcessError(1, args)
    monkeypatch.setattr(setup, 'run', run)
    monkeypatch.setattr(setup, 'configure_codex', lambda *args: pytest.fail('registered after failure'))
    with pytest.raises(subprocess.CalledProcessError):
        setup.finish(tmp_path, Path('python.exe'), 2)


def test_existing_source_never_reset_or_rewritten(monkeypatch, tmp_path):
    calls = []
    def run(args, *, capture=False):
        calls.append(args)
        if args[-1] == '--show-toplevel':
            return str(tmp_path)
        if args[-1] == 'HEAD':
            return 'wrong-source'
        pytest.fail(str(args))
    monkeypatch.setattr(setup, 'run', run)
    with pytest.raises(ValueError, match='Pinned source differs'):
        setup.checkout(tmp_path, setup.SOURCE, setup.TREE)
    assert all('reset' not in command and 'checkout' not in command for command in calls)


def test_checkout_sets_raw_line_endings_before_fetch(monkeypatch, tmp_path):
    path = tmp_path / 'source'
    calls = []
    def run(args, *, capture=False):
        calls.append(args)
        return { '--show-toplevel': str(path), 'HEAD': setup.SOURCE,
                 'HEAD^{tree}': setup.TREE, '--untracked-files=all': '' }.get(str(args[-1]))
    monkeypatch.setattr(setup, 'run', run)
    setup.checkout(path, setup.SOURCE, setup.TREE)
    config = next(i for i, args in enumerate(calls) if 'config' in args)
    fetch = next(i for i, args in enumerate(calls) if 'fetch' in args)
    assert config < fetch
    assert calls[config][-2:] == ['core.autocrlf', 'false']
    if sys.platform == 'win32':
        assert ['git', '-C', path, 'config', 'core.fscache', 'false'] in calls[:fetch]


def test_failed_command_is_not_ignored():
    with pytest.raises(subprocess.CalledProcessError):
        setup.run([sys.executable, '-c', 'raise SystemExit(7)'])


def test_clean_install_prepares_locked_native_dependencies_first(monkeypatch, tmp_path):
    calls = []
    monkeypatch.setattr(setup, 'run', lambda args: calls.append([str(a) for a in args]))
    # install changes only the subprocess environment and cwd; restore both afterwards.
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv('PYTHONUTF8', '1')
    monkeypatch.setenv('PYTHONPATH', '')
    monkeypatch.setenv('PIP_CACHE_DIR', '')
    setup.install(tmp_path, jobs=1)
    installs = [args for args in calls if 'pip' in args]
    assert len(installs) == 3
    assert installs[0][-1] == 'requirements-wheel-build.lock'
    assert '--require-hashes' in installs[0]
    assert installs[1][-1] == 'requirements-tools.lock'
    assert '--require-hashes' in installs[1]
    assert '--no-build-isolation' in installs[1]
    assert installs[2][-2:] == ['-e', '.']
    assert '--no-deps' in installs[2]
    assert calls[-1][-1] == '1'


@pytest.mark.parametrize('failure', ['requirements-wheel-build.lock', 'requirements-tools.lock'])
def test_native_dependency_install_failure_stops_before_build(monkeypatch, tmp_path, failure):
    monkeypatch.chdir(tmp_path)
    for key in ('PYTHONUTF8', 'PYTHONPATH', 'PIP_CACHE_DIR'):
        monkeypatch.setenv(key, '')
    def run(args):
        if args[-1] == failure:
            raise subprocess.CalledProcessError(1, args)
        if '--prepared' in args:
            pytest.fail('continued after dependency installation failed')
    monkeypatch.setattr(setup, 'run', run)
    with pytest.raises(subprocess.CalledProcessError):
        setup.install(tmp_path)


@pytest.mark.skipif(os.name != 'nt', reason='native PowerShell parser check runs in Windows CI')
def test_bootstrap_powershell_parses():
    script = setup.ROOT / 'scripts' / 'setup_windows.ps1'
    quoted = "'" + str(script).replace("'", "''") + "'"
    expression = (
        '$tokens=$null; $errors=$null; '
        f'[System.Management.Automation.Language.Parser]::ParseFile({quoted},'
        '[ref]$tokens,[ref]$errors) | Out-Null; '
        'if ($errors.Count) { $errors | Out-String | Write-Error; exit 1 }'
    )
    subprocess.run(['powershell.exe', '-NoProfile', '-Command', expression], check=True)

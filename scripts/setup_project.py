"""Install the checkout's research service without changing global Codex settings."""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import tomllib
import uuid

ROOT = Path(__file__).resolve().parents[1]
if not __package__:
    sys.path.insert(0, str(ROOT))
from scripts.build_workers import PARALLEL_MIN_BYTES, available_memory

UPSTREAM = 'https://github.com/DimbreathBot/AnimeGameData.git'
SOURCE_VERSION = '7.3'
INSTALL_REVISION = f'{SOURCE_VERSION}-v2'
SOURCE = '660786898272e87b5c80560aa4b1e0f6b7cd908c'
TREE = 'e71f095c6d92fe8b4b29d9edccb725e946936f03'
HISTORY = '26df1dfbdf05a82bbb1d97506859f3e1c40718d8'
HISTORY_TREE = 'd891ef1d95fdd6c27a1da8a32ea7a61b483647a6'
HISTORY_PLAN = 'desktop/backend/history-7.3.json'
SERVER = 'genshin-lore-research71'
PEAK = 22_000_000_000


def run(args, *, capture=False):
    """Stream diagnostics to the installer log; never ignore a failed command."""
    print('+', subprocess.list2cmdline([str(a) for a in args]), flush=True)
    result = subprocess.run(
        [str(a) for a in args], check=True, text=True,
        stdout=subprocess.PIPE if capture else None,
    )
    return result.stdout.strip() if capture else None


def history_plan(root):
    """Compile the four Event oracles and the Quest Review field proof, without any checkout."""
    files = {}

    def add(path, blob, digest):
        # Anchored literal sparse-checkout patterns. Never forward a glob, option
        # or relative traversal from an input manifest to Git.
        if (not re.fullmatch(r'(?:ExcelBinOutput|TextMap|BinOutput/Talk/(?:Activity|Quest))/[A-Za-z0-9_]+\.json', path)
                or not re.fullmatch('[0-9a-f]{40}', blob)
                or not re.fullmatch('[0-9a-f]{64}', digest)):
            raise ValueError('Invalid historical source declaration')
        item = {'blob': blob, 'sha256': digest}
        if files.setdefault(path, item) != item:
            raise ValueError('Conflicting historical file seals: ' + path)

    for name in ('scope', 'successor-scope', 'filmfest-scope', 'tps-glasses-chat-scope'):
        scope = json.loads((root / f'manifests/event-narrative/{name}.json').read_bytes())
        if (scope['source_commit'], scope['source_tree']) != (HISTORY, HISTORY_TREE):
            raise ValueError('Historical Event pin mismatch')
        for item in scope['files']:
            add(item['path'], item['blob'], item['sha256'])
    proof = json.loads((root / f'manifests/quest-derived-{SOURCE_VERSION}/review-field-continuity-v1.json').read_bytes())
    if (proof['old_source_commit'], proof['new_source_commit']) != (HISTORY, SOURCE):
        raise ValueError('Historical Quest Review pin mismatch')
    for path, item in proof['source_seals'].items():
        add(path, item['old_git_blob'], item['old_sha256'])
    if len(files) != 43:
        raise ValueError('Historical file scope changed')
    return {'contract': 'desktop-history-v1', 'source': SOURCE, 'commit': HISTORY,
            'tree': HISTORY_TREE, 'files': dict(sorted(files.items()))}


def checkout(path, commit, tree=None, *, workers=None, history=None):
    if history is not None and ((commit, tree) != (HISTORY, HISTORY_TREE) or history != history_plan(ROOT)):
        raise ValueError('Unexpected sparse checkout plan')
    if not path.exists():
        path.mkdir(parents=True)
        run(['git', 'init', path])
        run(['git', '-C', path, 'config', 'core.autocrlf', 'false'])
        if sys.platform == 'win32':
            # Parallel status scans of this large checkout can crash Git for Windows.
            # Limit the workaround to newly created source directories.
            run(['git', '-C', path, 'config', 'core.fscache', 'false'])
        run(['git', '-C', path, 'remote', 'add', 'origin', UPSTREAM])
        filters = []
        if history is not None:
            run(['git', '-C', path, 'config', 'remote.origin.promisor', 'true'])
            run(['git', '-C', path, 'config', 'remote.origin.partialclonefilter', 'blob:none'])
            run(['git', '-C', path, 'sparse-checkout', 'set', '--no-cone', '--',
                 *('/' + name for name in history['files'])])
            filters = ['--filter=blob:none']
        run(['git', '-C', path, 'fetch', '--depth', '1', *filters, 'origin', commit])
        parallel = ['-c', f'checkout.workers={workers}'] if workers else []
        run(['git', '-C', path, *parallel, 'checkout', '--detach', 'FETCH_HEAD'])
    # Existing or interrupted checkouts are never reset, cleaned or rewritten.
    actual = run(['git', '-C', path, 'rev-parse', '--show-toplevel'], capture=True)
    if Path(actual).resolve() != path.resolve():
        raise ValueError(f'Not a dedicated source checkout: {path}')
    if run(['git', '-C', path, 'rev-parse', 'HEAD'], capture=True) != commit:
        raise ValueError(f'Pinned source differs; preserved: {path}')
    if run(['git', '-C', path, 'status', '--porcelain', '--untracked-files=all'], capture=True):
        raise ValueError(f'Dirty source; preserved: {path}')
    if tree and run(['git', '-C', path, 'rev-parse', 'HEAD^{tree}'], capture=True) != tree:
        raise ValueError(f'Source tree differs: {path}')
    if history is not None:
        for name, item in history['files'].items():
            file = path / name
            if file.is_symlink() or not file.resolve().is_relative_to(path.resolve()) or not file.is_file():
                raise ValueError('Missing or unsafe historical source: ' + name)
            with file.open('rb') as stream:
                if hashlib.file_digest(stream, 'sha256').hexdigest() != item['sha256']:
                    raise ValueError('Historical source checksum mismatch: ' + name)


def configure_codex(root, python, config):
    """Append one project server; refuse conflicts and preserve the original bytes."""
    path = root / '.codex' / 'config.toml'
    expected = {
        'command': str(python),
        'args': [str(root / 'scripts' / 'serve_dialogue.py'), '--config', str(config)],
        'enabled': True, 'required': True,
        'startup_timeout_sec': 90, 'tool_timeout_sec': 60,
    }
    old = path.read_bytes() if path.exists() else b''
    parsed = tomllib.loads(old.decode('utf-8-sig'))
    existing = parsed.get('mcp_servers', {}).get(SERVER)
    if existing is not None:
        if existing != expected:
            raise ValueError(f'Existing MCP entry differs; not overwritten: {path}')
        return path
    lines = ['\n', f'[mcp_servers.{SERVER}]']
    for key, value in expected.items():
        lines.append(f'{key} = {json.dumps(value, ensure_ascii=False)}')
    suffix = ('\n'.join(lines) + '\n').encode('utf-8')
    # JSON string/array syntax is valid for these TOML values, including Windows paths.
    tomllib.loads((old + suffix).decode('utf-8-sig'))
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.is_symlink():
        raise ValueError(f'Config symlink is not changed: {path}')
    if path.exists():
        backup = path.with_name(f'config.toml.before-setup-{uuid.uuid4().hex}.bak')
        with backup.open('xb') as stream:
            stream.write(old)
    temporary = path.with_name(f'.setup-{uuid.uuid4().hex}.toml')
    with temporary.open('xb') as stream:
        stream.write(old + suffix)
    if (path.read_bytes() if path.exists() else b'') != old:
        raise ValueError('Config changed during setup; new draft preserved.')
    os.replace(temporary, path)
    return path


def headroom(root):
    from genshin_lore.storage_policy import available_headroom

    remaining = available_headroom(root, root)
    print(f'Available build storage after disk reserve and optional local policy: {remaining}', flush=True)
    if remaining < PEAK:
        raise ValueError('Full build requires 22 GB additional storage plus 1 GB disk reserve after setup inputs. Check disk free or an explicitly selected local policy. No data deleted.')
    return remaining


def venv_python(root):
    return root / '.venv' / ('Scripts/python.exe' if sys.platform == 'win32' else 'bin/python')


def build_limits(cpus, memory):
    """Bound parallel SQLite writers separately from ONNX inference."""
    cpus = max(1, cpus or 1)
    gib = memory / (1 << 30) if memory is not None else None
    if cpus >= 12 and gib is not None and gib >= 14:
        jobs = 6
    elif cpus >= 8 and gib is not None and gib >= 12:
        jobs = 4
    elif cpus >= 6 and gib is not None and gib >= 8:
        jobs = 3
    elif cpus >= 4 and (memory is None or memory >= PARALLEL_MIN_BYTES):
        jobs = 2
    else:
        jobs = 1
    return jobs, max(1, min(cpus // 2, 8)), 1024 if gib is not None and gib >= 6 else 0


def build_options(jobs):
    """Tune a fresh Windows install after the source checkout and model fetch."""
    if jobs is not None or sys.platform != 'win32':
        return ['--jobs', 2 if jobs is None else jobs]
    workers, threads, textmap = build_limits(os.cpu_count(), available_memory())
    return ['--jobs', workers, '--embedding-threads', threads, '--textmap-cache-mib', textmap]


def install(root, *, jobs=None):
    os.chdir(root)
    os.environ['PYTHONUTF8'] = '1'
    os.environ['PYTHONPATH'] = str(root / 'src')
    # Keep the installer's dependency download cache inside its measured project.
    os.environ['PIP_CACHE_DIR'] = str(root / 'cache' / 'pip')
    python = venv_python(root)
    if not python.exists():
        run([sys.executable, '-m', 'venv', root / '.venv'])
    run([python, '-c', 'import sys; sys.exit(0 if sys.version_info[:2] == (3,12) else 1)'])
    # hnswlib needs numpy/pybind11 at metadata/build time, before pip installs
    # its resolved runtime dependencies. Use the same pinned order as bundle CI.
    run([python, '-m', 'pip', 'install', '--require-hashes', '-r', 'requirements-wheel-build.lock'])
    run([python, '-m', 'pip', 'install', '--no-build-isolation', '--require-hashes',
         '-r', 'requirements-tools.lock'])
    run([python, '-m', 'pip', 'install', '--no-deps', '--no-build-isolation', '-e', '.'])
    # Dispatch after dependencies are installed, without installing into the system Python.
    # POSIX venv executables are often symlinks to the system interpreter;
    # resolving executable paths would mistake that system Python for the venv.
    if Path(sys.prefix).resolve() != (root / '.venv').resolve():
        run([python, root / 'scripts' / 'setup_project.py', '--prepared', '--logged',
             *([] if jobs is None else ['--jobs', jobs])])
        return
    finish(root, python, jobs)


def verify_runtime(root, python, config, runner):
    """Qualify once per setup check and discard only its private probe cards."""
    with tempfile.TemporaryDirectory(prefix='glr-check-') as cards:
        runner([python, root / 'scripts' / 'check_dialogue.py', '--config', config,
                '--check-sources', '--source-cards', cards])


def finish(root, python, jobs):
    # Versioned paths leave earlier installer sources and build receipts intact.
    source = root / 'data' / f'AnimeGameData-{INSTALL_REVISION}'
    historical = root / 'data' / 'AnimeGameData-history'
    output = root / 'data' / f'rebuilt-{INSTALL_REVISION}'
    cache = root / 'data' / 'model-cache'
    config = output / 'runtime-config.json'
    headroom(root)
    checkout(source, SOURCE, TREE)
    checkout(historical, HISTORY)
    run([python, root / 'scripts' / 'maintenance' / 'fetch_semantic_model.py', '--cache-root', cache])
    # Always enter the existing coordinator: it alone qualifies stage reuse.
    run([python, root / 'scripts' / 'build.py', '--source-version', SOURCE_VERSION,
         '--source', source,
         '--historical-source', historical, '--output-root', output,
         '--model-cache', cache, '--available-allocated-bytes', headroom(root),
         '--stage', 'all', *build_options(jobs)])
    verify_runtime(root, python, config, run)
    path = configure_codex(root, python, config)
    print(f'\nSETUP COMPLETE. Project MCP config: {path}\nOpen/trust this project in Codex, restart its MCP connection, and check /mcp.\nThis verifies data and MCP, not autonomous model answer quality.\nNative Codex does not automatically include the project citation renderer.', flush=True)


def main(*, expected_platform=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--jobs', type=int, choices=(1, 2, 3, 4, 6),
                        help='manual worker count (default: automatic on Windows, 2 on Linux)')
    parser.add_argument('--prepared', action='store_true', help=argparse.SUPPRESS)
    parser.add_argument('--logged', action='store_true', help=argparse.SUPPRESS)
    args = parser.parse_args()
    if sys.platform not in ('win32', 'linux') or (expected_platform and sys.platform != expected_platform):
        parser.error('Use setup.sh on Linux or setup.cmd on native Windows.')
    if not args.logged:
        logs = ROOT / 'data' / 'setup-logs'
        logs.mkdir(parents=True, exist_ok=True)
        log = logs / (datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S') + '-' + uuid.uuid4().hex[:8] + '.log')
        print(f'Installing; live log: {log}', flush=True)
        # Tee bytes without interpreting or rewriting child output.
        with log.open('xb') as stream:
            process = subprocess.Popen([sys.executable, __file__, *sys.argv[1:], '--logged'],
                                       stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
            for line in process.stdout:
                stream.write(line)
                stream.flush()
                sys.stdout.buffer.write(line)
                sys.stdout.buffer.flush()
            return process.wait()
    try:
        if args.prepared:
            finish(ROOT, venv_python(ROOT), args.jobs)
        else:
            install(ROOT, jobs=args.jobs)
        return 0
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        print(f'SETUP FAILED: {error}\nExisting sources, reports and data preserved.\nNative compilation requires C++ build tools and Python development headers (MSVC on Windows).', file=sys.stderr)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())

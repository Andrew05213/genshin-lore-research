"""Small, explicit qualification rules for local build stages."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import hashlib
from fnmatch import fnmatchcase
from importlib.metadata import PackageNotFoundError, version
import json
from pathlib import Path
import sqlite3
import sys

RECEIPT_CONTRACT = "local-build-stage-receipt-v3"
# Actual complete-verification contracts used by build.py. These describe
# verification execution, not logical identity or whole-game completeness.
SUCCESS_STATES = frozenset({"PASS", "PASS_PHYSICAL_PROJECTION", "PASS_COMPLETE_SOURCE_ROWSETS"})


def require_success(result):
    if not isinstance(result, dict) or not result:
        raise ValueError("verification rejected: missing nonempty result")
    states = [result[key] for key in ("status", "verdict") if key in result]
    if not states or any(not isinstance(value, str) for value in states):
        raise ValueError("verification rejected: missing status/verdict")
    states = [value.upper() for value in states]
    if len(set(states)) != 1 or any(value not in SUCCESS_STATES for value in states):
        raise ValueError("verification rejected: unknown, incomplete or conflicting status/verdict")
    if result.get("partial") is True or result.get("verification_completed") is False:
        raise ValueError("verification rejected: execution incomplete")
    if "verified" in result and result["verified"] is not True:
        raise ValueError("verification rejected: contradictory verified flag")
    return states[0]


def file_seal(path):
    path = Path(path)
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return {"size_bytes": path.stat().st_size, "sha256": digest.hexdigest()}


def code_scope(root, stage):
    """Explicit ownership only; unclassified code/contracts remain shared.

    Unknown stages retain a full fingerprint. This is not import inference:
    domain dependencies are reviewed in the existing build recipe directory.
    """
    policy_path = root / 'recipes/build-code-scopes.json'
    if not policy_path.exists():
        return None, None
    policy = load_object(policy_path)
    if (policy.get('contract') != 'explicit-build-code-scopes-v1'
            or policy.get('unknown_files') != 'shared' or policy.get('unknown_stages') != 'full'):
        raise ValueError('unknown build code scope policy')
    groups = policy['groups']
    selected = set()
    for name, group in groups.items():
        stages = set(group.get('stages', []))
        if 'stage_recipe' in group:
            stages.update(m['family'] for m in load_object(root/group['stage_recipe'])['mappings'])
        if stage in stages:
            selected.add(name)
    if stage == 'r0':
        selected.add('r0')  # R0 files are conservatively shared, not guessed by prefix.
    if not selected:
        return None, policy
    pending = list(selected)
    while pending:
        name = pending.pop()
        for dependency in groups.get(name, {}).get('depends', []):
            if dependency not in groups:
                raise ValueError('unknown explicit build code dependency: '+dependency)
            if dependency not in selected:
                selected.add(dependency)
                pending.append(dependency)
    return selected, policy


def _implementation_seals(paths):
    """Read all selected files afresh on both sides of every stage."""
    if sys.platform != 'win32' or len(paths) < 32:
        return {name: file_seal(path) for name, path in paths.items()}
    # Windows file-open latency dominates the hundreds of small code and
    # contract files. map preserves inventory order, including the first error.
    with ThreadPoolExecutor(max_workers=4, thread_name_prefix='code-seal') as pool:
        return dict(zip(paths, pool.map(file_seal, paths.values()), strict=True))


def _implementation_paths(root):
    paths = {}
    for directory, pattern in (("src", "*.py"), ("scripts", "*.py"), ("schemas", "*.sql"),
                               ("migrations", "*.sql"), ("recipes", "*.json"),
                               ("manifests", "*.json")):
        for path in sorted((root / directory).rglob(pattern)):
            paths[path.relative_to(root).as_posix()] = path
    for name in ("pyproject.toml", "requirements-build.txt"):
        if (root/name).is_file():
            paths[name] = root/name
    return paths


def _scope_files(root, available, stage):
    selected, policy = code_scope(root, stage)
    if selected is None:
        return 'conservative_full', list(available)
    patterns = {}
    for name, group in policy['groups'].items():
        for pattern in group['files']:
            directory, filename = pattern.rsplit('/', 1)
            if any(c in directory for c in '*?['):
                raise ValueError('build ownership requires explicit directories')
            patterns.setdefault(directory, []).append((name, filename))
    names = []
    for relative in available:
        directory, _, filename = relative.rpartition('/')
        owners = {name for name, pattern in patterns.get(directory, ()) if fnmatchcase(filename, pattern)}
        if len(owners) > 1:
            raise ValueError('overlapping build code ownership: '+relative)
        if not owners or selected.intersection(owners):
            names.append(relative)
    return sorted(selected), names


def _input_seals(paths):
    if len(paths) < 4:
        return {name: file_seal(path) for name, path in paths.items()}
    # Large component inputs can be hashed independently. As with code seals,
    # map yields results (including the first failure) in declaration order.
    with ThreadPoolExecutor(max_workers=4, thread_name_prefix='input-seal') as pool:
        return dict(zip(paths, pool.map(file_seal, paths.values()), strict=True))


def _identity_batch(root, source, history, requests):
    """One fresh inventory for a single dependency qualification boundary.

    Read the union of the required bytes once. Keep each stage's own code
    scope, declared input paths and parameters. No seals survive this call.
    """
    root = Path(root).resolve()
    available = _implementation_paths(root)
    code = {}
    declared = {}
    plans = []
    for inputs, parameters in requests:
        scope, names = _scope_files(root, available, parameters.get('stage'))
        for name in names:
            code[name] = available[name]
        paths = {str(Path(path).resolve()): path for path in inputs}
        declared.update(paths)
        plans.append((scope, names, paths, parameters))
    files = _implementation_seals(code)
    inputs = _input_seals(declared)
    environment = environment_identity()
    return [{"contract": RECEIPT_CONTRACT,
             "implementation_and_contracts": {name: files[name] for name in names},
             "code_scope": scope, "environment": environment,
             "source_root": str(Path(source).resolve()),
             "historical_source_root": str(Path(history).resolve()) if history else None,
             "stage_inputs": {path: inputs[path] for path in paths}, "parameters": parameters}
            for scope, names, paths, parameters in plans]


def pipeline_identity(root, source, history, *, inputs=(), parameters=None):
    """Stage-scoped code plus full source/input/environment/report bindings."""
    return _identity_batch(root, source, history, [(inputs, parameters or {})])[0]


def environment_identity():
    dependencies = {}
    for name in ("jsonschema", "mcp", "numpy"):
        try:
            dependencies[name] = version(name)
        except PackageNotFoundError:
            dependencies[name] = None
    return {"python": list(sys.version_info[:3]), "sqlite": sqlite3.sqlite_version,
            "dependencies": dependencies}


def load_object(path):
    value = json.loads(Path(path).read_text())
    if not isinstance(value, dict) or not value:
        raise ValueError("missing nonempty stage record: " + str(path))
    return value


def _dependency_receipt(directory, name, snapshot):
    receipt = load_object(directory / "verified.json")
    if receipt.get("contract") != RECEIPT_CONTRACT or receipt.get("independent_verifier_completed") is not True:
        raise ValueError("dependency requires current complete verification: " + name)
    for record in ("build.json", "verify.json", "invocation.json"):
        if receipt.get("records", {}).get(record) != file_seal(directory / record):
            raise ValueError("dependency report drift: " + name)
    require_success(load_object(directory / "verify.json"))
    identity = receipt.get("identity", {})
    invocation = load_object(directory / "invocation.json")
    if (identity.get("parameters", {}).get("stage") != name
            or invocation.get("stage") != name or invocation.get("identity") != identity
            or receipt.get("source_snapshot") != snapshot or invocation.get("source_snapshot") != snapshot):
        raise ValueError("dependency stage identity mismatch: " + name)
    return receipt


def qualify_stage_dependencies(root, source, history, dependencies, snapshot):
    """Reconcile every v3 receipt against a new, jointly measured set of files."""
    entries = [(Path(directory), name) for directory, name in dependencies]
    if not entries:
        return []
    receipts = [_dependency_receipt(directory, name, snapshot) for directory, name in entries]
    identities = _identity_batch(root, source, history, [
        (r['identity'].get('stage_inputs', {}), r['identity']['parameters']) for r in receipts
    ])
    artifacts = {directory / 'artifact.sqlite': directory / 'artifact.sqlite' for directory, _ in entries}
    seals = _input_seals(artifacts)
    paths = []
    for (directory, name), receipt, actual in zip(entries, receipts, identities, strict=True):
        artifact = directory / 'artifact.sqlite'
        if actual != receipt['identity']:
            raise ValueError("dependency implementation/input identity drift: " + name)
        if seals[artifact] != receipt.get("artifact"):
            raise ValueError("dependency artifact drift: " + name)
        if any(Path(str(artifact) + suffix).exists() for suffix in ("-wal", "-shm", "-journal")):
            raise ValueError("dependency SQLite sidecar: " + name)
        paths.extend([artifact, directory / 'verified.json'])
    return paths


def qualify_stage_dependency(root, source, history, directory, name, snapshot):
    """Check an exact current dependency; shared by orchestration and consumers."""
    return qualify_stage_dependencies(root, source, history, [(directory, name)], snapshot)

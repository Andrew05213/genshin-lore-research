"""Strict 7.1 physical source checks for bounded Event projections."""
from __future__ import annotations

import subprocess
from pathlib import Path

from .event_narrative_source import array_records, git_blob, pairs, sha

COMMIT = '9587d1afbd9ab0419cdd00dc05ecd114b9e3fe99'
TREE = 'aa578c08c402af39b41f1ffc95124d10f5410272'
SNAPSHOT = 'anime-game-data:7.1:' + COMMIT


def check_files(root: Path, scope: dict) -> None:
    from .source_versions import scope_pin
    version, commit, tree = scope_pin(scope)
    root = Path(root).resolve()
    if subprocess.check_output(['git', '-C', str(root), 'rev-parse', 'HEAD'], text=True).strip() != commit:
        raise ValueError('Event 7.1 checkout commit')
    if subprocess.check_output(['git', '-C', str(root), 'rev-parse', 'HEAD^{tree}'], text=True).strip() != tree:
        raise ValueError('Event 7.1 checkout tree')
    if subprocess.check_output(['git', '-C', str(root), 'status', '--porcelain'], text=True).strip():
        raise ValueError('Event 7.1 source checkout dirty')
    # Resolve one ordered batch per scope. Keep independent checks of every
    # working file and its Git object, including during the second pass.
    entries = scope['files']
    blobs = subprocess.check_output(
        ['git', '-C', str(root), 'rev-parse', *(commit + ':' + item['path'] for item in entries)],
        text=True,
    ).splitlines()
    for entry, blob in zip(entries, blobs, strict=True):
        path = root / entry['path']
        if (path.stat().st_size != entry['size_bytes'] or sha(path) != entry['sha256']
                or git_blob(path) != entry['blob'] or blob != entry['blob']):
            raise ValueError('Event 7.1 source bytes mismatch: ' + entry['path'])

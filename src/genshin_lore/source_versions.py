"""Explicit source pins. Game version is independent of schema/parser format."""

import subprocess


PINS = {
    '7.1': ('9587d1afbd9ab0419cdd00dc05ecd114b9e3fe99', 'aa578c08c402af39b41f1ffc95124d10f5410272'),
    '7.2': ('d54f6f0d423ded9d055bb740a3e5f3aa8f2667f1', '5b334e711319726c504da95dbfe6ebb26baaa7d3'),
    '7.3': ('660786898272e87b5c80560aa4b1e0f6b7cd908c', 'e71f095c6d92fe8b4b29d9edccb725e946936f03'),
}

# The v1 candidate runtime itself is sealed in existing profiles. Keep its
# exact snapshot resolvable without changing that runtime or the build pins.
RETAINED_73_V1 = ('7.3', '663f2f3ea151be236d223b7fc3860df101edfac4',
                  'd1878ccdd3c4d233ba80303be258e77050cf0f79')


def source_pin(snapshot):
    """Accept only a declared exact snapshot; never latest or another commit."""
    for version, (commit, tree) in PINS.items():
        if snapshot == f'anime-game-data:{version}:{commit}':
            return version, commit, tree
    if snapshot == f'anime-game-data:7.3:{RETAINED_73_V1[1]}':
        return RETAINED_73_V1
    raise ValueError('unsupported exact source snapshot')


def qualified_blob_ids(root, commit, tree, paths):
    """Read the small, fixed input set for one provider in a single Git process.

    Both the builder and the independent verifier perform their own fresh
    revision and worktree checks. Neither receives the other's file bytes.
    """
    names = sorted(paths)
    git = ['git', '--no-optional-locks', '-C', str(root)]
    objects = subprocess.check_output(
        [*git, 'rev-parse', 'HEAD', 'HEAD^{tree}', *('HEAD:' + path for path in names)],
        text=True,
    ).splitlines()
    if objects[:2] != [commit, tree] or len(objects) != len(names) + 2:
        raise ValueError('source commit/tree or blob count mismatch')
    if subprocess.check_output([*git, 'status', '--porcelain', '--untracked-files=all']):
        raise ValueError('source checkout is dirty')
    return dict(zip(names, objects[2:], strict=True))


R0_IMPLEMENTATION_PATHS = (
    'src/genshin_lore/batch_m3_physical.py',
    'src/genshin_lore/batch_m0_baseline.py',
    'recipes/textmap-layout-7.2.json',
    'recipes/textmap-layout-7.3.json',
)


def r0_identity(snapshot, implementation):
    """Expected metadata only; the independent oracle still rebuilds every row."""
    import hashlib
    import json
    version, _, _ = source_pin(snapshot)
    if version == '7.1':
        return ('pb-batch-m3-r0-physical-7.1:23e78b08f997ab610cd55a11f91f2f4c252260af',
                'ir-batch-m3-r0-physical-7.1:9fc2c32cc6bb81dd6091e504d43e40bdcf930ea2')
    def digest(value):
        return hashlib.sha256(json.dumps(value,sort_keys=True,separators=(',',':')).encode()).hexdigest()[:40]
    parser = f'pb-r0-{version}:' + digest(['physical-file-storage-v2',implementation])
    return parser, f'ir-r0-{version}:' + digest([snapshot,parser])


def scope_pin(scope):
    """Require a scope's independently declared commit/tree to match its snapshot."""
    version, commit, tree = source_pin(scope['snapshot_id'])
    if (commit, tree) != PINS[version] or (scope['source_commit'], scope['source_tree']) != (commit, tree):
        raise ValueError('source scope commit/tree mismatch')
    return version, commit, tree

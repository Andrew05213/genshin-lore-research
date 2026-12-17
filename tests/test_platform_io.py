"""Cross-process platform behavior; no game sources or database fixtures."""
import os
from pathlib import Path
import subprocess
import sys

from genshin_lore.platform_io import lock_exclusive, ordered_file_bytes, unlock, peak_rss_bytes, sync_directory
from genshin_lore.artifact_io import write_json_exclusive
from genshin_lore.build_metrics import start_measurement, finish_measurement
from genshin_lore.batch_release import fsync_file
import pytest


@pytest.mark.parametrize("workers", [1, 4])
def test_ordered_reads_preserve_bytes_duplicates_and_new_passes(tmp_path, workers):
    inventory = {
        "空 # 100%.txt": b"",
        "z": b"z" * (256 * 1024),
        "large": bytes(range(256)) * 4097,
        "a": b"\x00\xff",
    }
    for name, data in inventory.items():
        (tmp_path / name).write_bytes(data)
    names = [*inventory, "a", "large"]
    assert list(ordered_file_bytes(tmp_path, iter(names), workers=workers)) == [
        (name, inventory[name]) for name in names
    ]
    (tmp_path / "a").write_bytes(b"new")
    assert list(ordered_file_bytes(tmp_path, ["a"], workers=workers)) == [("a", b"new")]


def test_prefetch_is_bounded_and_fails_in_input_order(tmp_path):
    (tmp_path / "present").write_bytes(b"first")
    requested = []

    def names():
        for name in ["present", "missing-1", "missing-2", *map(str, range(50))]:
            requested.append(name)
            yield name

    reads = ordered_file_bytes(tmp_path, names(), workers=3)
    assert next(reads) == ("present", b"first")
    assert len(requested) <= 6
    with pytest.raises(FileNotFoundError, match="missing-1"):
        next(reads)
    assert len(requested) <= 7
    assert list(reads) == []
    with pytest.raises(ValueError, match="positive"):
        list(ordered_file_bytes(tmp_path, [], workers=0))


def test_lock_excludes_another_process_and_unlocks(tmp_path):
    path = tmp_path/'stable.lock'
    fd = os.open(path, os.O_RDWR | os.O_CREAT, 0o600)
    code = '''import os,sys
from genshin_lore.platform_io import lock_exclusive
fd=os.open(sys.argv[1],os.O_RDWR)
try:
    lock_exclusive(fd,blocking=False)
except OSError:
    raise SystemExit(3)
finally:
    os.close(fd)
'''
    try:
        lock_exclusive(fd)
        first = subprocess.run([sys.executable,'-c',code,str(path)],timeout=10)
        assert first.returncode == 3
        unlock(fd)
        second = subprocess.run([sys.executable,'-c',code,str(path)],timeout=10)
        assert second.returncode == 0
    finally:
        os.close(fd)


def test_publication_still_rejects_overwrite_and_syncs(tmp_path):
    path = tmp_path/'report.json'
    write_json_exclusive(path,{'status':'synthetic'})
    original=path.read_bytes()
    with pytest.raises(ValueError,match='already exists'):
        write_json_exclusive(path,{'status':'changed'})
    assert path.read_bytes()==original
    sync_directory(tmp_path)
    fsync_file(path)


def test_metrics_are_real_or_explicitly_unavailable():
    result=finish_measurement(start_measurement())
    assert result['cpu_user_seconds']>=0
    assert result['cpu_system_seconds']>=0
    peak=peak_rss_bytes()
    assert peak is None or peak>0
    assert result['peak_rss_bytes'] is None or result['peak_rss_bytes']>0


def test_platform_modules_import_without_posix_only_imports():
    from genshin_lore import batch_m1_textmap, narrative_7_1_build, quest_talk_7_1_build
    assert callable(narrative_7_1_build.build)
    assert callable(quest_talk_7_1_build.build)
    assert batch_m1_textmap._peak_rss_bytes()>0

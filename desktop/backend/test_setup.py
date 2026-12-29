"""Synthetic desktop setup tests; no personal configuration or network access."""

import importlib.util
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import threading
from unittest import mock

import pytest

SPEC = importlib.util.spec_from_file_location(
    "desktop_setup", Path(__file__).with_name("setup.py")
)
setup = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(setup)


def test_release_layout_has_only_file_digests_and_counts():
    from desktop.packaging.build_windows import check_layout

    commit = setup.existing_setup.SOURCE
    raw = (setup.ROOT / "recipes/textmap-layout-7.3.json").read_bytes()
    check_layout(raw, commit)
    plan = json.loads(raw)

    def encode(value):
        return (json.dumps(value, sort_keys=True, indent=2) + "\n").encode()

    counts = plan["counts_by_sha256"]
    key = next(iter(counts))
    for unsafe in (
        encode({**plan, "example": "synthetic"}),
        encode({**plan, "commit": "0" * 40}),
        encode({**plan, "counts_by_sha256": {**counts, key: counts[key] + 1}}),
        encode(plan).replace(key.encode(), b"synthetic"),
        # JSON parsers commonly ignore an earlier value with the same key.
        encode(plan).replace(b'{', b'{"commit": "synthetic",', 1),
    ):
        with pytest.raises(ValueError):
            check_layout(unsafe, commit)


def test_release_stages_only_the_installer_and_checksum(tmp_path):
    from desktop.packaging.build_windows import stage_release

    installer = tmp_path / "Setup.exe"
    installer.write_bytes(b"synthetic executable")
    (tmp_path / "private.glrkey").write_bytes(b"synthetic")
    (tmp_path / "private.glrchunk").write_bytes(b"synthetic")
    directory = tmp_path / "release"
    digest = hashlib.sha256(installer.read_bytes()).hexdigest()
    with pytest.raises(ValueError, match="changed"):
        stage_release(directory, installer, "0" * 64)
    assert not directory.exists()
    stage_release(directory, installer, digest)
    assert sorted(p.name for p in directory.iterdir()) == ["Setup.exe", "Setup.exe.sha256"]
    assert (directory / "Setup.exe").read_bytes() == installer.read_bytes()
    assert (directory / "Setup.exe.sha256").read_text("ascii") == f"{digest}  Setup.exe\n"
    with pytest.raises(FileExistsError):
        stage_release(directory, installer, digest)


def payload(tmp_path, **changes):
    data = tmp_path / "data"
    result = {
        "action": "preview",
        "dataMode": "existing",
        "config": str(tmp_path / "runtime-config.json"),
        "dataDir": str(data),
        "semantic": False,
        "clients": ["codex", "claude", "generic"],
        "project": str(tmp_path),
    }
    result.update(changes)
    return result


def test_preview_does_not_write_and_configure_preserves_and_backs_up(tmp_path):
    codex = tmp_path / ".codex/config.toml"
    codex.parent.mkdir()
    codex.write_text('model = "test"\n', encoding="utf-8")
    claude = tmp_path / ".mcp.json"
    claude.write_text('{"mcpServers":{"other":{"command":"tool"}}}', encoding="utf-8")
    old_codex, old_claude = codex.read_bytes(), claude.read_bytes()
    result = setup.execute(payload(tmp_path))
    assert "Generic MCP JSON" in result["text"]
    assert codex.read_bytes() == old_codex and claude.read_bytes() == old_claude
    assert len(list(tmp_path.rglob("*.bak"))) == 0
    with mock.patch.object(setup, "verify") as verify:
        result = setup.execute(payload(tmp_path, action="configure"))
    verify.assert_called_once()
    assert setup.SERVER in json.loads(claude.read_text(encoding="utf-8"))["mcpServers"]
    assert (
        json.loads(claude.read_text(encoding="utf-8"))["mcpServers"]["other"]["command"]
        == "tool"
    )
    backups = list(tmp_path.rglob("*.bak"))
    assert len(backups) == 2
    assert {p.read_bytes() for p in backups} == {old_codex, old_claude}
    assert "Backups:" in result["text"]
    with mock.patch.object(setup, "verify"):
        setup.execute(payload(tmp_path, action="configure"))
    assert len(list(tmp_path.rglob("*.bak"))) == 2


def test_conflict_prevents_all_writes(tmp_path):
    claude = tmp_path / ".mcp.json"
    old = json.dumps({"mcpServers": {setup.SERVER: {"command": "other"}}}).encode()
    claude.write_bytes(old)
    with (
        mock.patch.object(setup, "verify"),
        pytest.raises(ValueError, match="Conflicting"),
    ):
        setup.execute(payload(tmp_path, action="configure"))
    assert claude.read_bytes() == old
    assert not (tmp_path / ".codex").exists()


def test_failed_second_write_restores_first(tmp_path):
    codex = tmp_path / ".codex/config.toml"
    codex.parent.mkdir()
    codex.write_bytes(b'model = "existing"\n')
    changes, _ = setup.drafts(tmp_path / "config.json", ["codex", "claude"], tmp_path)
    replace = setup.os.replace

    def fail_second(src, dst):
        if Path(dst).name == ".mcp.json":
            raise OSError("simulated failure")
        return replace(src, dst)

    with (
        mock.patch.object(setup.os, "replace", side_effect=fail_second),
        pytest.raises(OSError),
    ):
        setup.apply(changes, tmp_path)
    assert codex.read_bytes() == b'model = "existing"\n'
    assert not (tmp_path / ".mcp.json").exists()


def test_build_selection_reuses_pins_and_only_downloads_model_when_selected(tmp_path):
    data = tmp_path / "data"
    config = data / "rebuilt-7.3-v2/runtime-config.json"
    with (
        mock.patch.object(setup.shutil, "which", return_value="git"),
        mock.patch.object(setup.existing_setup, "headroom", return_value=40_000_000_000),
        mock.patch.object(setup.existing_setup, "checkout",
                          side_effect=lambda p, *args, **kw: p.mkdir(exist_ok=True)) as checkout,
        mock.patch.object(setup, "run", side_effect=lambda args:
                          args[-1].mkdir() if "--cache-root" in args else None) as run,
        mock.patch.object(setup, "verify") as verify,
    ):
        setup.prepare("build", config, data, False)
        assert (
            setup.existing_setup.SOURCE,
            setup.existing_setup.TREE,
        ) in [call.args[1:] for call in checkout.call_args_list]
        command = run.call_args.args[0]
        assert "--without-semantic" in command and "--model-cache" not in command
        verify.assert_called_once_with(config)
        run.reset_mock()
        setup.prepare("build", config, data, True)
        assert len(run.call_args_list) == 2
        assert "--model-cache" in run.call_args_list[1].args[0]
        assert "--without-semantic" not in run.call_args_list[1].args[0]


@pytest.mark.parametrize("physical,commit", [(16, 6), (6, 16), (8, 0)])
def test_windows_memory_includes_commit_headroom(monkeypatch, physical, commit):
    def report(ptr):
        status = ptr._obj
        assert status.length == 64
        status.available = physical << 30
        status.commit_available = commit << 30
        return 1

    from scripts import build_workers

    api = mock.Mock()
    api.kernel32.GlobalMemoryStatusEx.side_effect = report
    monkeypatch.setattr(build_workers, "sys", mock.Mock(platform="win32"))
    monkeypatch.setattr(build_workers.ctypes, "windll", api, raising=False)
    assert setup.available_memory() == min(physical, commit) << 30


def test_tuning_uses_available_memory_and_keeps_small_machines_serial():
    gib = 1 << 30
    assert setup.build_limits(20, 14 * gib) == (6, 8, 1024)
    assert setup.build_limits(20, 13 * gib) == (4, 8, 1024)
    assert setup.build_limits(8, 15 * gib) == (4, 4, 1024)
    assert setup.build_limits(8, 9 * gib) == (3, 4, 1024)
    assert setup.build_limits(4, 5 * gib) == (2, 2, 0)
    assert setup.build_limits(4, None) == (2, 2, 0)
    assert setup.build_limits(2, 3 * gib) == (1, 1, 0)
    assert setup.build_limits(None, None) == (1, 1, 0)


def test_parallel_inputs_join_before_build_and_verify_once_at_configure(tmp_path):
    barrier = threading.Barrier(3, timeout=5)
    data = tmp_path / "data"
    config = data / "rebuilt-7.3-v2/runtime-config.json"
    calls = []

    def checkout(path, *args, **kwargs):
        barrier.wait()
        path.mkdir()
        calls.append(path.name)

    def run(command):
        if "--cache-root" in command:
            barrier.wait()
            command[-1].mkdir()
            calls.append("model")
        else:
            assert sorted(calls) == ["AnimeGameData-7.3-v2", "AnimeGameData-history", "model"]
            assert command[command.index("--jobs") + 1] == "6"
            assert command[command.index("--embedding-threads") + 1] == "8"
            calls.append("build")

    req = payload(tmp_path, action="prepare", dataMode="build", config=str(config),
                  clients=["generic"], willConfigure=True, semantic=True)
    with (
        mock.patch.object(setup.shutil, "which", return_value="git"),
        mock.patch.object(setup.existing_setup, "headroom", return_value=40_000_000_000),
        mock.patch.object(setup.existing_setup, "checkout", side_effect=checkout),
        mock.patch.object(setup, "available_memory", return_value=14 << 30),
        mock.patch.object(setup.os, "cpu_count", return_value=20),
        mock.patch.object(setup, "run", side_effect=run),
        mock.patch.object(setup, "verify") as verify,
    ):
        assert "pending" in setup.execute(req)["text"]
        assert calls[-1] == "build"
        verify.assert_not_called()
        setup.execute({**req, "action": "configure", "dataMode": "existing"})
        verify.assert_called_once_with(config)


def test_interrupted_transfer_preserves_diagnostics_and_allows_retry(tmp_path):
    data = tmp_path / "data"
    data.mkdir()
    source, history, cache = data / "source", data / "history", data / "cache"
    seen = []

    def transfer(path, *args, **kwargs):
        if path.exists():
            assert path == history
            return
        path.mkdir()
        if path.name == "source":
            seen.append(path)
            if len(seen) == 1:
                (path / "diagnosis").write_text("partial")
                raise ValueError("interrupted")

    with mock.patch.object(setup.existing_setup, "headroom", return_value=40_000_000_000), \
         mock.patch.object(setup.existing_setup, "checkout", side_effect=transfer):
        with pytest.raises(ValueError, match="interrupted"):
            setup.inputs(data, source, history, cache, False)
        assert not source.exists() and history.is_dir()
        setup.inputs(data, source, history, cache, False)
        assert source.is_dir() and history.is_dir() and not cache.exists()
        assert (seen[0] / "diagnosis").read_text() == "partial"


def test_no_transfer_without_space_and_no_build_after_failed_input(tmp_path):
    data = tmp_path / "data"
    config = data / "rebuilt-7.3-v2/runtime-config.json"
    with (
        mock.patch.object(setup.shutil, "which", return_value="git"),
        mock.patch.object(setup.existing_setup, "headroom", return_value=22_000_000_000) as headroom,
        mock.patch.object(setup.existing_setup, "checkout", side_effect=ValueError("pin")) as checkout,
        mock.patch.object(setup, "run") as run,
        mock.patch.object(setup, "verify") as verify,
    ):
        with pytest.raises(ValueError, match="空间不足"):
            setup.prepare("build", config, data, False)
        checkout.assert_not_called()
        headroom.return_value = 40_000_000_000
        with pytest.raises(ValueError, match="pin"):
            setup.prepare("build", config, data, False)
        run.assert_not_called()
        verify.assert_not_called()


def test_existing_and_later(tmp_path):
    config = tmp_path / "config.json"
    with mock.patch.object(setup, "verify") as verify:
        setup.prepare("existing", config, tmp_path, False)
        verify.assert_called_once_with(config)
        verify.reset_mock()
        setup.prepare("later", config, tmp_path, False)
        verify.assert_not_called()


def test_cli_utf8_result_and_invalid_request(tmp_path):
    script = str(Path(setup.__file__))
    req = payload(tmp_path, clients=["generic"])
    proc = subprocess.run(
        [sys.executable, script],
        input=json.dumps(req, ensure_ascii=False).encode(),
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
    )
    assert proc.returncode == 0, proc.stdout
    line = proc.stdout.decode("utf-8").splitlines()[-1]
    assert json.loads(line.removeprefix("GLR_RESULT="))["config"] == req["config"]
    proc = subprocess.run(
        [sys.executable, script], input=b"{}\n", stdout=subprocess.PIPE
    )
    assert proc.returncode != 0


def test_paths_and_clients_are_validated(tmp_path):
    with pytest.raises(ValueError, match="absolute"):
        setup.execute(payload(tmp_path, config="relative"))
    with pytest.raises(ValueError, match="clients"):
        setup.execute(payload(tmp_path, clients=["unknown"]))


def test_missing_git_and_wrong_generated_path_do_not_fetch(tmp_path):
    data = tmp_path / "data"
    config = data / "rebuilt-7.3-v2/runtime-config.json"
    with (
        mock.patch.object(setup.shutil, "which", return_value=None),
        mock.patch.object(setup.existing_setup, "checkout") as checkout,
        pytest.raises(ValueError, match="Git is required"),
    ):
        setup.prepare("build", config, data, False)
    checkout.assert_not_called()
    assert not data.exists()
    with (
        mock.patch.object(setup.shutil, "which", return_value="git"),
        mock.patch.object(setup.existing_setup, "checkout") as checkout,
        pytest.raises(ValueError, match="generated path"),
    ):
        setup.prepare("build", tmp_path / "wrong.json", data, False)
    checkout.assert_not_called()


def test_invalid_existing_config_prevents_writes(tmp_path):
    with (
        mock.patch.object(setup, "verify", side_effect=ValueError("invalid runtime")),
        pytest.raises(ValueError, match="invalid runtime"),
    ):
        setup.execute(payload(tmp_path, action="configure"))
    assert not (tmp_path / ".mcp.json").exists()
    assert not (tmp_path / ".codex").exists()

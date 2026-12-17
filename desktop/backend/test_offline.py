"""Tiny synthetic archives exercise the complete transfer and setup boundary."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
import stat
from unittest import mock
import zipfile

import pytest

from desktop.backend import offline, setup


def write(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value), encoding="utf-8")


def synthetic(tmp_path, monkeypatch, semantic):
    root = tmp_path / "source build"
    model = b"synthetic model"
    model_seals = {"test.onnx": {"size_bytes": len(model), "sha256": hashlib.sha256(model).hexdigest()}}
    monkeypatch.setattr(offline, "model_files", lambda: model_seals)
    for name in offline.members(semantic):
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(model if name.endswith(".onnx") else ("fixture " + name).encode())

    def seal(name):
        return offline.file_seal(root / name)

    components = [{
        "source_key": "synthetic-" + name,
        "runtime_manifest": f"../{name}/verified.json",
        "runtime_manifest_sha256": seal(name + "/verified.json")["sha256"],
        "artifact": seal(name + "/artifact.sqlite"),
    } for name in sorted(offline.COMPONENTS)]
    bundle = offline.BUNDLE.removeprefix("metadata/")
    write(root / offline.CORPUS, {
        "snapshot": {"id": offline.SNAPSHOT, "version": "7.3"},
        "corpus_ref": "candidate-7.3-high-value-v1",
        "product_bundle": {"path": bundle, "sha256": seal(offline.BUNDLE)["sha256"]},
        "provenance_dependency": seal(offline.PROVENANCE),
        "components": components,
        "adapter_implementation_sha256": {
            p.name: offline.file_seal(p)["sha256"]
            for p in (offline.ROOT / "src/genshin_lore").glob("research71_candidate_*.py")
            if p.stem != "research71_candidate_query"
        },
    })
    profile = {"corpus_manifest": offline.CORPUS.removeprefix("metadata/"),
               "evidence_product_bundle": bundle, "derived_index": seal(offline.INDEX)}
    write(root / offline.LITERAL, profile)
    bindings = {"artifacts": {"local": "must never be copied"}}
    if semantic:
        artifacts = {k: seal("semantic/" + v) for k, v in offline.SEMANTIC_FILES.items()}
        write(root / offline.SEMANTIC, {
            **profile,
            "semantic_discovery": {"lexicon": artifacts.pop("lexicon"), "artifacts": artifacts},
        })
        bindings["semantic_discovery"] = {"model_cache": str(root / "model-cache")}
    config = offline.runtime_config(semantic)
    write(root / config["bindings"], bindings)
    write(root / "runtime-config.json", config)
    write(root / "preferences.json", {"secret": "do not transfer"})
    return root / "runtime-config.json"


def archive(tmp_path, monkeypatch, semantic=False):
    config = synthetic(tmp_path, monkeypatch, semantic)
    target = tmp_path / "personal.glrpack"
    with mock.patch.object(offline, "qualify") as qualify:
        assert offline.create(config, target) == target
        qualify.assert_called_once()
    return target


@pytest.mark.parametrize("semantic", [False, True])
def test_roundtrip_only_allowlisted_runtime_and_new_absolute_bindings(tmp_path, monkeypatch, semantic):
    package = archive(tmp_path, monkeypatch, semantic)
    data = tmp_path / "换机 # 100%"
    with zipfile.ZipFile(package) as zipped:
        assert set(zipped.namelist()) == offline.members(semantic) | {offline.CATALOG}
        assert not any(name.endswith(("preferences.json", "bindings.json", ".exe", ".py"))
                       for name in zipped.namelist())
    config = offline.install(package, data)
    assert config == data / "offline-7.3/runtime-config.json"
    values = offline.load_object(config)
    bindings = offline.load_object(config.parent / values["bindings"])
    assert len(bindings["artifacts"]) == 35
    for name, value in bindings["artifacts"].items():
        path = Path(value)
        assert path.is_file() and path.is_relative_to(config.parent)
        assert path.parent.name == name.removeprefix("synthetic-")
    assert Path(bindings["provenance_artifact"]).is_file()
    assert ("semantic_discovery" in bindings) is semantic
    if semantic:
        assert (config.parent / "runtime-config.literal.json").is_file()
        assert all(Path(value).exists() for value in bindings["semantic_discovery"].values())
    with pytest.raises(ValueError, match="已有"):
        offline.install(package, data)


@pytest.mark.parametrize("cpus", [1, 12])
def test_extraction_checks_multiblock_streams_and_monotonic_progress(tmp_path, monkeypatch, capsys, cpus):
    monkeypatch.setattr(offline.os, "cpu_count", lambda: cpus)
    payloads = {f"data/{i}.sqlite": bytes([i]) * (2**20 + i + 1) for i in range(5)}
    archive = tmp_path / "streams.zip"
    with zipfile.ZipFile(archive, "x", compression=zipfile.ZIP_DEFLATED) as out:
        for name, data in payloads.items():
            out.writestr(name, data)
    expected = {name: {"size_bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()}
                for name, data in payloads.items()}
    with zipfile.ZipFile(archive) as opened:
        offline.extract_files(opened, tmp_path / "fresh", expected, sum(map(len, payloads.values())))
    assert all((tmp_path / "fresh" / name).read_bytes() == value for name, value in payloads.items())
    steps = [int(s.split()[0].split("=")[1]) for s in capsys.readouterr().out.splitlines()]
    assert steps == sorted(set(steps)) and steps[-1] == 100


def test_export_requires_real_qualification_and_never_overwrites(tmp_path, monkeypatch):
    config = synthetic(tmp_path, monkeypatch, False)
    target = tmp_path / "personal.glrpack"
    with pytest.raises(FileNotFoundError):
        offline.create(config, target)
    assert not target.exists()
    target.write_bytes(b"previous")
    with pytest.raises(ValueError, match="覆盖"):
        offline.create(config, target)
    assert target.read_bytes() == b"previous"


@pytest.mark.parametrize("attack", ["traversal", "duplicate", "symlink", "corrupt", "unsealed", "pin", "missing"])
def test_archive_corruption_is_rejected_before_activation(tmp_path, monkeypatch, attack):
    original = archive(tmp_path, monkeypatch, semantic=True)
    package = tmp_path / "invalid.glrpack"
    with zipfile.ZipFile(original) as src, zipfile.ZipFile(package, "x") as dst:
        catalog = json.loads(src.read(offline.CATALOG))
        for name in sorted(offline.members(True)):
            data = src.read(name)
            if name == offline.INDEX:
                if attack == "missing":
                    continue
                if attack == "corrupt":
                    data = b"!" * len(data)
                if attack == "symlink":
                    info = zipfile.ZipInfo(name)
                    info.external_attr = (stat.S_IFLNK | 0o777) << 16
                    dst.writestr(info, data)
                    continue
                if attack == "duplicate":
                    with pytest.warns(UserWarning):
                        dst.writestr(name, data)
                        dst.writestr(name, data)
                    continue
            if (attack == "unsealed" and name == "quest_talk/artifact.sqlite"
                    or attack == "pin" and name.endswith(".onnx")):
                data = b"!" * len(data)
                catalog["files"][name]["sha256"] = hashlib.sha256(data).hexdigest()
            dst.writestr(name, data)
        if attack == "traversal":
            dst.writestr("../../outside.exe", b"forbidden")
        dst.writestr(offline.CATALOG, json.dumps(catalog))
    destination = tmp_path / "install"
    with pytest.raises(ValueError):
        offline.install(package, destination)
    assert not (destination / "offline-7.3").exists()
    assert not (tmp_path / "outside.exe").exists()


def test_headroom_and_setup_verification_are_required(tmp_path, monkeypatch):
    package = archive(tmp_path, monkeypatch)
    data = tmp_path / "install"
    with mock.patch.object(offline, "available_headroom", return_value=1):
        with pytest.raises(ValueError, match="空间"):
            offline.install(package, data)
    assert not data.exists()
    raw = {"action": "prepare", "dataMode": "pack", "semantic": False, "clients": [],
           "project": str(tmp_path), "config": str(data / "offline-7.3/runtime-config.json"),
           "package": str(package), "dataDir": str(data)}
    with mock.patch.object(setup, "verify") as verify:
        assert setup.execute(raw)["config"] == raw["config"]
        verify.assert_called_once_with(Path(raw["config"]))
    with pytest.raises(ValueError, match="路径"):
        setup.execute({**raw, "config": str(tmp_path / "outside.json")})

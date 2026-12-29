"""New snapshot routing must never relabel historical evidence or qualify it."""
import hashlib
import json
from pathlib import Path

import pytest

from genshin_lore.source_versions import PINS, source_pin
from genshin_lore.schema20_7_1_candidate import qualify_source
from genshin_lore.schema20_7_1_special import coordinate


@pytest.mark.parametrize("version", ["7.1", "7.2", "7.3"])
def test_registered_exact_source(version):
    commit, tree = PINS[version]
    snapshot = f"anime-game-data:{version}:{commit}"
    assert source_pin(snapshot) == (version, commit, tree)


def test_73_v1_identity_is_readable_but_not_a_new_build_target(tmp_path):
    from genshin_lore.source_versions import scope_pin
    commit = "663f2f3ea151be236d223b7fc3860df101edfac4"
    tree = "d1878ccdd3c4d233ba80303be258e77050cf0f79"
    snapshot = f"anime-game-data:7.3:{commit}"
    assert source_pin(snapshot) == ("7.3", commit, tree)
    assert PINS["7.3"] != (commit, tree)
    with pytest.raises(ValueError, match="retained snapshot"):
        qualify_source(tmp_path, snapshot)
    with pytest.raises(ValueError, match="commit/tree"):
        scope_pin(dict(snapshot_id=snapshot, source_commit=commit, source_tree=tree))
    with pytest.raises(ValueError, match="exact source"):
        source_pin(f"anime-game-data:7.2:{commit}")


@pytest.mark.parametrize("version", sorted(PINS))
def test_book_music_worker_accepts_the_registered_snapshot(version, tmp_path):
    from scripts.maintenance.native_book_music_scope import parse_args
    target = tmp_path / "bound-scopes/native-book-music.json"
    args = parse_args(["--source-version", version, "--message-artifact", "message.sqlite",
                       "--output", str(target)])
    assert args.source_version == version
    assert args.output == target
    assert args.message_runtime.parent.name == f"native-archive-{version}"


@pytest.mark.parametrize("snapshot", [
    "anime-game-data:7.3:" + PINS["7.2"][0], "anime-game-data:7.2:" + PINS["7.3"][0],
    "latest", "anime-game-data:7.2:latest", "anime-game-data:7.2:" + PINS["7.1"][0],
    "anime-game-data:7.1:" + PINS["7.2"][0], None,
])
def test_no_version_or_commit_fallback(snapshot):
    with pytest.raises(ValueError, match="exact source"):
        source_pin(snapshot)


def test_same_coordinate_in_new_snapshot_keeps_distinct_identity():
    path, pointer = "ExcelBinOutput/Synthetic.json", "/0"
    old = coordinate(path, pointer)
    new = coordinate(path, pointer, snapshot_id=f"anime-game-data:7.2:{PINS['7.2'][0]}")
    assert old != new
    assert new == coordinate(path, pointer, snapshot_id=f"anime-game-data:7.2:{PINS['7.2'][0]}")


@pytest.mark.parametrize("version", ["7.1", "7.2", "7.3"])
def test_source_qualification_exact_pin_and_cleanliness(monkeypatch, version):
    import genshin_lore.schema20_7_1_candidate as assembly
    commit, tree = PINS[version]
    snapshot = f"anime-game-data:{version}:{commit}"
    replies = iter([commit, tree, ""])
    monkeypatch.setattr(assembly.subprocess, "check_output", lambda *a, **kw: next(replies))
    qualify_source(Path("synthetic"), snapshot)
    replies = iter([commit, tree, " M synthetic.json"])
    with pytest.raises(ValueError, match="clean"):
        qualify_source(Path("synthetic"), snapshot)
    replies = iter([PINS["7.1" if version == "7.2" else "7.2"][0]])
    with pytest.raises(ValueError, match="commit/tree"):
        qualify_source(Path("synthetic"), snapshot)


@pytest.mark.parametrize("version", ["7.2", "7.3"])
def test_new_source_contract_is_not_historical_acceptance(version):
    root = Path(__file__).resolve().parents[1]
    for recipe in (f"m3-{version}-provider-mappings.json", f"special-core-{version}-mappings.json"):
        data = json.loads((root / "recipes" / recipe).read_text())
        assert data["product_accepted"] is False
        for row in data["mappings"]:
            assert row["status"] == "UNBUILT_SOURCE_MIGRATION"
            assert row["source_commit"] == PINS[version][0]
            assert "candidate_artifact" not in row
            assert "parser_build_id" not in row
            assert "ingest_run_id" not in row


@pytest.mark.parametrize("version", ["7.1", "7.2", "7.3"])
def test_special_provider_rules_cover_the_pinned_historical_families(version):
    root = Path(__file__).resolve().parents[1] / "manifests" / f"special-core-{version}"
    scope = json.loads((root / "input-contract-v1.json").read_bytes())
    rules = json.loads((root / "historical-rules-v1.json").read_bytes())
    assert rules["source_snapshot"] == scope["source_snapshot"]
    assert source_pin(rules["source_snapshot"]) == (version, *PINS[version])
    historical = {item["family"]: item["provider_contract"] for item in scope["contracts"]
                  if item["kind"] == "HISTORICAL_SPECIAL"}
    assert set(historical) == {"quest_codex_archive", "world_archive"}
    for name, contract in historical.items():
        assert rules[name]["provider_contract"] == contract


def test_special_contract_pin_cannot_be_forged(tmp_path):
    from genshin_lore.special_core_7_1_build import build
    contract = tmp_path / "contract.json"
    contract.write_text(json.dumps({
        "source_snapshot": f"anime-game-data:7.2:{PINS['7.2'][0]}",
        "source_commit": PINS["7.1"][0], "source_tree": PINS["7.1"][1],
    }))
    artifact = tmp_path / "artifact.sqlite"
    with pytest.raises(ValueError, match="pin mismatch"):
        build(tmp_path, "synthetic", artifact, contract_path=contract)
    assert not artifact.exists()


@pytest.mark.parametrize("version", ["7.2", "7.3"])
def test_source_authored_voice_fields_keep_physical_pointers(version):
    from genshin_lore.character_7_1_voice import decode_fetter_lut, decode_fetter_item
    lut = decode_fetter_lut("synthetic", {"gameTrigger": "Fetter", "gameTriggerArgs": 10,
                                        "fileID": 20}, source_version=version)
    assert (lut.slot, lut.item_path) == ("10", "BinOutput/Voice/Items/20.json")
    item, audio = decode_fetter_item(lut.item_path, "synthetic", {
        "gameTrigger": "Fetter", "gameTriggerArgs": 10, "guid": "synthetic",
        "sourceNames": [{"sourceFileName": "synthetic.wem", "avatarName": "synthetic", "rate": 1.0}],
    }, source_version=version)
    assert item.variant_count == 1
    assert audio[0].pointer == "/synthetic/sourceNames/0"
    assert audio[0].audio_path == "synthetic.wem"
    with pytest.raises(ValueError, match="category/key/slot"):
        decode_fetter_item(lut.item_path, "synthetic", {"gameTrigger": "Fetter"}, source_version=version)


def test_rename_missing_legacy_id_is_not_guessed():
    from genshin_lore.character_7_1_physical import decode_primary_row
    row = {"relatedAvatarID": 42, "multiLangDefaultNameList": [], "JLOMDPAMHIB": 9}
    decoded = decode_primary_row("ExcelBinOutput/AvatarRenameExcelConfigData.json", 0,
                                 row, json.dumps(row), source_version="7.2")
    assert ("relatedAvatarID", 42) in decoded.source_fields
    assert all(name != "renameID" for name, value in decoded.source_fields)
    with pytest.raises(ValueError, match="renameID"):
        decode_primary_row("ExcelBinOutput/AvatarRenameExcelConfigData.json", 0, row, json.dumps(row))


@pytest.mark.parametrize("version", ["7.2", "7.3"])
def test_authored_quest_talk_and_independent_decoder(version):
    from genshin_lore.quest_talk_7_1_physical import decode_talk, decode_quest, root_signature_digest
    from genshin_lore.quest_talk_7_1_verify import decode_talk_source, decode_quest_source
    talk = {"talkId": 10, "dialogList": [{"id": 11, "nextDialogs": [12],
              "talkContentTextMapHash": 99}, {"id": 12}]}
    decoded = decode_talk(talk, [], registered_signatures={root_signature_digest(talk)}, source_version=version)
    oracle = decode_talk_source(talk, {"shapes": []}, version)
    assert decoded["native_id"] == oracle[2] == 10
    assert decoded["nodes"][0]["pointer"] == oracle[3][0]["pointer"] == "/dialogList/0"
    assert decoded["nodes"][0]["next"] == oracle[3][0]["next"] == [12]
    quest = {"id": 5, "subQuests": [{"subId": 6}], "talks": [{"id": 10, "initDialog": 11}]}
    decoded = decode_quest(quest, registered_signatures={root_signature_digest(quest)}, source_version=version)
    oracle = decode_quest_source(quest, {"shapes": []}, version)
    assert decoded["child_pointers"] == ["/subQuests/0"]
    assert oracle[:3] == (5, "subQuests", [{"subId": 6}])
    assert decoded["references"][0]["pointer"] == oracle[3][0]["pointer"] == "/talks/0"


@pytest.mark.parametrize("version", ["7.2", "7.3"])
def test_new_quest_shapes_do_not_guess_unknown_fields_or_speaker(version):
    from genshin_lore.quest_talk_7_1_physical import decode_talk, root_signature_digest
    root = {"talkId": 9, "opaque": 123}
    with pytest.raises(ValueError, match="unregistered"):
        decode_talk(root, [], registered_signatures=set(), source_version=version)
    result = decode_talk(root, [], registered_signatures={root_signature_digest(root)}, source_version=version)
    assert result["kind"] == "mapping_unresolved" and not result["nodes"]
    assert "speaker" not in result


@pytest.mark.parametrize("version", ["7.1", "7.2", "7.3"])
def test_subtitle_scope_uses_exact_git_path_order(version):
    root = Path(__file__).resolve().parents[1] / "manifests"
    scope = json.loads((root / f"direct-text-{version}/subtitle-scope.json").read_bytes())
    paths = [item["path"] for item in scope["files"]]
    assert paths == sorted(set(paths))
    assert len(paths) == scope["file_denominator"]


def test_73_contract_cross_references_are_portable_and_sealed():
    root = Path(__file__).resolve().parents[1]
    manifests = root / "manifests"
    commit, tree = PINS["7.3"]
    source = json.loads((manifests / "source/upstream-7.3.json").read_bytes())
    assert (source["commit"], source["tree"]) == (commit, tree)
    assert source_pin(source["snapshot"]) == ("7.3", commit, tree)

    def check(path, digest):
        assert path.startswith("manifests/") and "\\" not in path
        assert hashlib.sha256((root / path).read_bytes()).hexdigest() == digest

    for name, key in (("quest-talk-7.3/source-scope.json", "root_signature_manifest"),
                      ("special-core-7.3/input-contract-v1.json", "inherited_rule_contract")):
        scope = json.loads((manifests / name).read_bytes())
        assert (scope["source_commit"], scope["source_tree"]) == (commit, tree)
        check(scope[key]["path"], scope[key]["sha256"])
    for name in ("aux-quest-scope-v1.json", "book-music-scope-v1.json", "bulk-scope.json"):
        scope = json.loads((manifests / "native-archive-7.3" / name).read_bytes())
        check(scope["selection_manifest"], scope["selection_sha256"])
        selection = json.loads((root / scope["selection_manifest"]).read_bytes())
        assert (selection["source_commit"], selection["source_tree"]) == (commit, tree)
        assert selection["sources"] == scope["sources"]
    event = manifests / "event-narrative-7.3/component-16-18-physical-scope-v1.json"
    check("manifests/event-narrative-7.3/component-15-scope-v1.json",
          json.loads(event.read_bytes())["event15_scope_sha256"])

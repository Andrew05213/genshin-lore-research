"""Private, relocatable copies of one locally verified Windows 7.2 runtime.

This is a runtime transfer, never a source-stage cache or a release receipt.
Only open archives from a trusted local build. Hashes detect corruption and
do not authenticate a third-party publisher.
"""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import sys
import tempfile
import threading
import time
import uuid
import zipfile
import zlib

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT), str(ROOT / "src")]
from genshin_lore.storage_policy import available_headroom  # noqa: E402
from scripts import setup_project  # noqa: E402
from scripts.build_support import (  # noqa: E402
    file_seal, load_object, pipeline_identity, qualify_stage_dependency, require_success,
)

FORMAT = "glr-private-runtime-7.2-v1"
SNAPSHOT = "anime-game-data:7.2:" + setup_project.SOURCE
CATALOG = "glrpack.json"
PREFIX = "metadata/manifests/"
CORPUS = PREFIX + "research/candidate-7.2-complete-v1.json"
BUNDLE = PREFIX + "product/candidate-7.2-complete-bundle-v1.json"
LITERAL = PREFIX + "research/candidate-7.2-complete-profile-v1.json"
SEMANTIC = PREFIX + "research/candidate-7.2-semantic-profile-v1.json"
INDEX = "research_index/artifact.sqlite"
PROVENANCE = "r0/artifact.sqlite"
SEMANTIC_FILES = {"metadata": "metadata.sqlite", "hnsw": "index.hnsw", "lexicon": "lexicon.sqlite"}
COMPONENTS = frozenset("""
character_foundation character_lore character_text character_voice codexquest document
event_10 event_11 event_12 event_13 event_14 event_15 event_16 event_17 event_18
gcg_card loading_tips mail narrative_dialog narrative_npc narrative_reminder
native_aux_quest native_book_music native_bulk native_high_value native_message native_successor
quest_narrative quest_review quest_review_binding quest_talk readable schema20_core subtitle talk_physical
""".split())


def require(condition, message):
    if not condition:
        raise ValueError(message)


def members(semantic):
    """Only these exact regular files may enter a new runtime directory."""
    names = {
        CORPUS, BUNDLE, LITERAL, INDEX, PROVENANCE,
        PREFIX + "research/candidate-7.2-agent-runtime-v2.json",
        PREFIX + "research-7.2/7.2-capability-registry-v1.json",
    }
    for stage in COMPONENTS:
        names.update((stage + "/artifact.sqlite", stage + "/verified.json"))
    if semantic:
        names.update((SEMANTIC, PREFIX + "research/candidate-7.2-semantic-agent-runtime-v1.json"))
        names.update("semantic/" + name for name in SEMANTIC_FILES.values())
        names.update("model-cache/model/" + name for name in model_files())
    return names


def model_files():
    return load_object(ROOT / "recipes/embedding-model.json")["files"]


def runtime_config(semantic):
    return {
        "corpus": CORPUS, "index": INDEX,
        "bindings": "semantic-bindings.json" if semantic else "complete-bindings.json",
        "profile": SEMANTIC if semantic else LITERAL,
    }


def layout(root, semantic):
    corpus = load_object(root / CORPUS)
    require(corpus["snapshot"] == {"id": SNAPSHOT, "version": "7.2"}
            and corpus["corpus_ref"] == "candidate-7.2-high-value-v1"
            and Path(corpus["product_bundle"]["path"]).as_posix() == BUNDLE.removeprefix("metadata/"),
            "离线包的来源版本或资料清单不匹配。")
    adapters = {p.name for p in (ROOT / "src/genshin_lore").glob("research71_candidate_*.py")
                if p.stem != "research71_candidate_query"}
    require(set(corpus["adapter_implementation_sha256"]) == adapters, "离线包的适配器清单不匹配。")
    receipt_paths = {f"../{name}/verified.json": name for name in COMPONENTS}
    stages = {}
    for component in corpus["components"]:
        stage = receipt_paths.get(component["runtime_manifest"])
        key = component["source_key"]
        require(stage and isinstance(key, str) and key not in stages,
                "需要用支持离线导出的新版安装器完整构建一次。原有资料仍可直接连接。")
        stages[key] = stage
    require(len(stages) == len(COMPONENTS) and set(stages.values()) == COMPONENTS,
            "离线包未包含全部来源组件。")
    for profile in (LITERAL, SEMANTIC) if semantic else (LITERAL,):
        value = load_object(root / profile)
        require(Path(value["corpus_manifest"]).as_posix() == CORPUS.removeprefix("metadata/")
                and value["evidence_product_bundle"] == corpus["product_bundle"]["path"]
                and ("semantic_discovery" in value) == (profile == SEMANTIC),
                "离线包的运行配置不匹配。")
    return stages


def qualify(root, semantic, stages, cache):
    """Recheck the live source build before exporting any runtime bytes."""
    index = load_object(root / "research_index/verified.json")
    identity = index["identity"]
    source = Path(identity["source_root"])
    history = Path(identity["historical_source_root"])
    required = ("research_index", "r0", *sorted(stages.values()))
    for i, stage in enumerate(required, 1):
        qualify_stage_dependency(ROOT, source, history, root / stage, stage, SNAPSHOT)
        print(f"GLR_PROGRESS={i * 100 // len(required)} 核验本机资料  ·  {i} / {len(required)}", flush=True)
    if not semantic:
        return
    print("GLR_PHASE=核验本机语义索引和向量模型", flush=True)
    from scripts.builders.semantic import check_model

    check_model(cache)
    directory = root / "semantic"
    receipt = load_object(directory / "verified.json")
    identity = receipt["identity"]
    params = identity["parameters"]
    require(receipt["contract"] == "local-semantic-stage-v1"
            and receipt["independent_verifier_completed"] is True
            and params["stage"] == "semantic"
            and identity == load_object(directory / "invocation.json")["identity"]
            and identity == pipeline_identity(ROOT, source, history, inputs=identity["stage_inputs"],
                                              parameters=params),
            "语义索引缺少与当前构建一致的完整核验回执。")
    names = {*SEMANTIC_FILES.values(), "vectors.npy", "scope.json", "build.json",
             "verify.json", "invocation.json"}
    require(receipt["files"] == {name: file_seal(directory / name) for name in names},
            "语义索引或核验记录已变更。")
    require_success(load_object(directory / "verify.json"))


class Progress:
    def __init__(self, total, label):
        self.total, self.label, self.written, self.last = total, label, 0, -1
        self.lock = threading.Lock()
        self.cancelled = threading.Event()

    def copy(self, src, dst, size):
        digest = hashlib.sha256()
        remaining = size
        while remaining:
            if self.cancelled.is_set():
                raise InterruptedError("离线资料导入已停止。")
            block = src.read(min(remaining, 2 ** 20))
            require(block, "离线包文件被截断。")
            dst.write(block)
            digest.update(block)
            remaining -= len(block)
            with self.lock:
                self.written += len(block)
                percent = self.written * 100 // self.total
                if percent != self.last:
                    print(f"GLR_PROGRESS={percent} {self.label}", flush=True)
                    self.last = percent
        require(not src.read(1), "离线包文件长度发生变化。")
        return {"size_bytes": size, "sha256": digest.hexdigest()}


def qualified_sources(config):
    """Both transfer formats start from the same freshly verified local build."""
    config = Path(config).resolve()
    root = config.parent
    values = {k: Path(v).as_posix() for k, v in load_object(config).items()}
    semantic = values.get("profile") == SEMANTIC
    require(values == runtime_config(semantic), "只支持本机生成的 7.2 运行配置。")
    stages = layout(root, semantic)
    bindings = load_object(root / values["bindings"])
    cache = Path(bindings["semantic_discovery"]["model_cache"]) if semantic else None
    print("GLR_PHASE=核验原始构建记录和数据文件", flush=True)
    qualify(root, semantic, stages, cache)
    sources = {}
    for name in sorted(members(semantic)):
        path = cache / name.removeprefix("model-cache/") if name.startswith("model-cache/") else root / name
        require(path.is_file() and not path.is_symlink() and path.resolve().is_relative_to(
            cache.resolve() if name.startswith("model-cache/") else root), "离线包来源路径异常。")
        sources[name] = (path, path.stat().st_size)
    return root, semantic, stages, sources


def create(config, target):
    target = Path(target).absolute()
    require(target.suffix.lower() == ".glrpack" and not os.path.lexists(target),
            "请选择新的 .glrpack 文件，已有文件不会被覆盖。")
    root, semantic, stages, sources = qualified_sources(config)
    total = sum(size for _, size in sources.values())
    require(available_headroom(root, target.parent) >= total + total // 100 + 1_000_000,
            "导出目录可用空间不足。请选择剩余空间较大的磁盘。")
    progress = Progress(total, "正在导出个人离线包")
    print("GLR_PHASE=正在导出个人离线包", flush=True)
    seals = {}
    temp = target.with_name(target.name + "." + uuid.uuid4().hex + ".partial")
    with zipfile.ZipFile(temp, "x", compression=zipfile.ZIP_DEFLATED, compresslevel=1) as archive:
        for name, (path, size) in sources.items():
            with path.open("rb") as src, archive.open(name, "w", force_zip64=True) as dst:
                seals[name] = progress.copy(src, dst, size)
        check_seals(root, stages, semantic, seals)
        archive.writestr(CATALOG, json.dumps({"format": FORMAT, "snapshot": SNAPSHOT,
                                              "semantic": semantic, "files": seals}, sort_keys=True))
    if os.name == "nt":
        temp.rename(target)  # Windows rename fails if the target now exists.
    else:
        os.link(temp, target)
        temp.unlink()
    return target


def check_seals(root, stages, semantic, seals):
    corpus = load_object(root / CORPUS)
    require(seals[BUNDLE]["sha256"] == corpus["product_bundle"]["sha256"]
            and seals[PROVENANCE] == corpus["provenance_dependency"], "来源库或资料清单校验失败。")
    for component in corpus["components"]:
        stage = stages[component["source_key"]]
        require(seals[stage + "/artifact.sqlite"] == component["artifact"]
                and seals[stage + "/verified.json"]["sha256"] == component["runtime_manifest_sha256"],
                "来源组件或核验回执不匹配。")
    for profile in (LITERAL, SEMANTIC) if semantic else (LITERAL,):
        derived = load_object(root / profile)["derived_index"]
        require(all(derived[k] == v for k, v in seals[INDEX].items()), "研究索引校验失败。")
    if semantic:
        overlay = load_object(root / SEMANTIC)["semantic_discovery"]
        for key, name in SEMANTIC_FILES.items():
            expected = overlay["lexicon"] if key == "lexicon" else overlay["artifacts"][key]
            require(all(expected[k] == v for k, v in seals["semantic/" + name].items()),
                    "语义索引校验失败。")
        for name, seal in model_files().items():
            require(seals["model-cache/model/" + name] == seal, "本地向量模型校验失败。")


def inspect_archive(archive):
    entries = archive.infolist()
    names = {item.filename for item in entries}
    require(len(entries) == len(names) and CATALOG in names
            and archive.getinfo(CATALOG).file_size <= 128 * 1024,
            "离线包目录异常。")
    catalog = json.loads(archive.read(CATALOG))
    semantic, files = catalog["semantic"], catalog["files"]
    require(catalog["format"] == FORMAT and catalog["snapshot"] == SNAPSHOT
            and type(semantic) is bool and isinstance(files, dict)
            and set(files) == members(semantic) and names == {*files, CATALOG},
            "离线包版本不兼容，或文件清单不完整。")
    total = 0
    for item in entries:
        require(item.orig_filename == item.filename and not item.is_dir()
                and stat.S_IFMT(item.external_attr >> 16) in (0, stat.S_IFREG)
                and not item.flag_bits & 1
                and item.compress_type in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED),
                "离线包只能包含常规文件。")
        if item.filename != CATALOG:
            record = files[item.filename]
            require(type(record["size_bytes"]) is int and record["size_bytes"] == item.file_size > 0
                    and re.fullmatch(r"[0-9a-f]{64}", record["sha256"]), "离线包校验信息不完整。")
            total += item.file_size
    return semantic, files, total


def write_settings(stage, destination, stages, semantic):
    # Build all path bindings locally. Never install a config or executable
    # supplied by an archive, or rewrite qualified component/receipt bytes.
    bindings = {"provenance_artifact": str(destination / PROVENANCE),
                "artifacts": {key: str(destination / name / "artifact.sqlite")
                              for key, name in stages.items()}}

    def write(name, value):
        with (stage / name).open("x", encoding="utf-8") as stream:
            json.dump(value, stream, ensure_ascii=False, indent=2, sort_keys=True)

    write("complete-bindings.json", bindings)
    if semantic:
        write("runtime-config.literal.json", runtime_config(False))
        bindings["semantic_discovery"] = {
            **{key: str(destination / "semantic" / name) for key, name in SEMANTIC_FILES.items()},
            "model_cache": str(destination / "model-cache"),
        }
        write("semantic-bindings.json", bindings)
        write("runtime-config.semantic.json", runtime_config(True))
    write("runtime-config.json", runtime_config(semantic))


def publish_directory(stage, destination):
    # File scanners can briefly keep an extracted file open on Windows.
    # Never replace a destination or fall back to a non-atomic file copy.
    for delay in (0, 0.05, 0.15, 0.35, 0.75, 1.5):
        if delay:
            time.sleep(delay)
        require(not os.path.lexists(destination), "离线资料目标已存在。")
        try:
            stage.rename(destination)
            return
        except PermissionError:
            if os.name != "nt" or delay == 1.5:
                raise


def extract_files(archive, stage, files, total):
    """Each entry owns a unique file in private staging. Publish only after all checks."""
    progress = Progress(total, "解压并核验离线资料")

    def extract(name):
        target = stage / name
        target.parent.mkdir(parents=True, exist_ok=True)
        with archive.open(name) as src, target.open("xb") as dst:
            seal = progress.copy(src, dst, files[name]["size_bytes"])
        require(seal == files[name], "离线资料文件校验失败。")

    workers = min(3, max(1, (os.cpu_count() or 1) // 2))
    # Start the largest independent streams first. Each ZipExtFile checks its
    # own CRC, and each output gets a separate SHA-256 while it is written.
    names = sorted(files, key=lambda name: (-files[name]["size_bytes"], name))
    with ThreadPoolExecutor(max_workers=workers, thread_name_prefix="glr-import") as pool:
        pending = [pool.submit(extract, name) for name in names]
        try:
            for task in as_completed(pending):
                task.result()
        except BaseException:
            progress.cancelled.set()
            for task in pending:
                task.cancel()
            raise


def install(package, data):
    """Publish only an intact, newly staged runtime. Leave failed staging for diagnosis."""
    data = Path(data).resolve()
    destination = data / "offline-7.2"
    require(not os.path.lexists(destination), "此目录已有离线资料。请直接连接或另选新的目录。")
    try:
        with zipfile.ZipFile(package) as archive:
            semantic, files, total = inspect_archive(archive)
            require(available_headroom(data, data) >= total + 4_000_000, "离线资料安装空间不足。")
            data.mkdir(parents=True, exist_ok=True)
            stage = Path(tempfile.mkdtemp(dir=data, prefix=".import-"))
            extract_files(archive, stage, files, total)
            stages = layout(stage, semantic)
            check_seals(stage, stages, semantic, files)
            write_settings(stage, destination, stages, semantic)
            publish_directory(stage, destination)
    except (zipfile.BadZipFile, zlib.error, KeyError, TypeError, AttributeError, UnicodeError) as exc:
        raise ValueError("离线包损坏或格式不受支持。") from exc
    return destination / "runtime-config.json"


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    print(create(args.config, args.output))

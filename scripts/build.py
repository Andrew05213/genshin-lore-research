"""Rebuild the bounded 7.1 data product from source, never from deployed DBs.

Each stage records its original builder and independent source verifier result.
Resume accepts only a verified artifact with the same seal; failed stages are
preserved and cannot be silently reused. Generated bindings are local metadata,
not inherited release acceptance.
"""

from __future__ import annotations
import argparse
import importlib
import json
from pathlib import Path
import sqlite3
import subprocess
import os
import sys
import time
import shutil

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT)]
from scripts.build_component import qualify, sha
from scripts.build_workers import PARALLEL_MIN_BYTES, WorkerTree, available_memory, build_limits
from scripts.build_support import (
    RECEIPT_CONTRACT,
    load_object,
    pipeline_identity,
    require_success,
    qualify_stage_dependencies,
)

SNAPSHOT = "anime-game-data:7.1:9587d1afbd9ab0419cdd00dc05ecd114b9e3fe99"
STAGES = (
    "core",
    "character",
    "narrative",
    "simple",
    "quest",
    "codex",
    "r0",
    "readable",
    "events",
    "native",
    "index",
    "semantic",
)
# Internal subdivisions inherit the parent's CLI preflight. Public single
# stages keep their full sequence and never depend on a scheduler being active.
WORKER_GROUPS = {
    "quest_sources": "quest", "quest_followup": "quest", "talk_physical": "quest",
    "event_sources": "events", "event_quest": "events",
    "native_base": "native", "native_successor": "native", "native_high_value": "native",
}
# A single verified final image plus file-bound R0 removes the second index
# image and repeated identities. These are additional build budgets; the real
# source experiment must confirm them, not redefine the project hard limit.
FULL_BUILD_PEAK_BYTES = 20_000_000_000
INDEX_BUILD_PEAK_BYTES = 7_000_000_000
VACUUM_FULL_PEAK_BYTES = 26_000_000_000
VACUUM_INDEX_PEAK_BYTES = 14_000_000_000


def load(path):
    return json.loads(Path(path).read_text())


def write(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    raw = json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2) + "\n"
    if path.exists():
        if path.read_text() != raw:
            raise FileExistsError("binding drift: " + str(path))
    else:
        with path.open("x") as stream:
            stream.write(raw)


def module(name):
    return importlib.import_module("genshin_lore." + name)


def seal(path):
    return {"size_bytes": Path(path).stat().st_size, "sha256": sha(path)}


def allocated(paths):
    """Allocated bytes of owned paths, with inode and nested-root deduplication."""
    from genshin_lore.batch_space import _walk_bytes

    seen = set()
    return sum(_walk_bytes(Path(root), seen)[1] for root in paths)


def accounting_root(output):
    """Only an explicit project policy needs unrelated checkout allocations."""
    from genshin_lore import storage_policy

    if storage_policy.PROJECT_HARD_LIMIT_BYTES is not None or storage_policy.PROJECT_WARNING_BYTES is not None:
        return ROOT
    return Path(output)


def build_allocation(output):
    # The default budget covers writes under this output, even when the
    # source and a previous release are both inside the installation tree.
    return allocated(tuple(dict.fromkeys((accounting_root(output), Path(output)))))


def release(path):
    with sqlite3.connect(
        Path(path).resolve().as_uri() + "?mode=ro&immutable=1", uri=True
    ) as db:
        for table, column in [
            ("release", "manifest_json"),
            ("release", "payload"),
            ("release", "json"),
            ("foundation_release", "manifest_json"),
            ("event_narrative_release", "manifest_json"),
            ("document_release", "manifest_json"),
            ("native_archive_release", "manifest_json"),
            ("subtitle_release", "manifest_json"),
            ("readable_release", "manifest_json"),
            ("talk_physical_release", "manifest_json"),
            ("gcg_card_release", "manifest_json"),
            ("loading_tip_release", "manifest_json"),
            ("mail_release", "manifest_json"),
            ("native71_release", "manifest_json"),
            ("event71_release", "manifest_json"),
            ("codex_release", "manifest_json"),
        ]:
            try:
                return json.loads(
                    db.execute(f"SELECT {column} FROM {table}").fetchone()[0]
                )
            except sqlite3.OperationalError:
                continue
        if {r[1] for r in db.execute("PRAGMA table_info(release)")} >= {
            "snapshot_id",
            "source_commit",
            "source_tree",
            "contract",
            "parser_build_id",
            "ingest_run_id",
        }:
            db.row_factory = sqlite3.Row
            return dict(db.execute("SELECT * FROM release").fetchone())
    raise ValueError("no declared release in " + str(path))


def script_verify(name, arguments, result):
    env = {**os.environ, "PYTHONPATH": str(ROOT / "src")}
    subprocess.run(
        [sys.executable, "-X", "utf8", str(ROOT / "scripts" / name), *map(str, arguments)],
        cwd=ROOT,
        env=env,
        check=True,
    )
    return load(result)


def capability_descriptions(caps, version):
    """Keep executable proof ceilings, never copy old artifact/run acceptance."""
    statuses = {
        'ACCEPTED_EXACT_REPLACEMENT': 'SOURCE_VERIFIED_BOUNDED_CANDIDATE',
        'ACCEPTED_STANDALONE_CANDIDATE': 'SOURCE_VERIFIED_BOUNDED_CANDIDATE',
        'ACCEPTED_BOUNDED_CAPABILITY': 'SOURCE_VERIFIED_BOUNDED_CANDIDATE',
        'PHYSICAL_TEXT_STANDALONE_CANDIDATE_ACCEPTED': 'SOURCE_VERIFIED_BOUNDED_CANDIDATE',
        'PHYSICAL_CAPABILITY_ACCEPTED': 'SOURCE_VERIFIED_PHYSICAL_CAPABILITY',
        'RAW_ONLY_ACCEPTED': 'SOURCE_VERIFIED_RAW_CAPABILITY',
    }
    descriptions = []
    for cap in caps['capabilities']:
        item = {k: cap[k] for k in ('capability_id', 'family', 'limitations', 'supported_operations')}
        item['status'] = cap['status'] if version == '7.1' else statuses[cap['status']]
        descriptions.append(item)
    return descriptions


class Rebuild:
    def __init__(self, source, output, history, *, source_version="7.1"):
        self.source = source.resolve()
        self.output = output.resolve()
        self.history = history.resolve() if history else None
        from genshin_lore.source_versions import PINS
        self.source_version = source_version
        commit, _ = PINS[source_version]
        self._snapshot = f"anime-game-data:{source_version}:{commit}"
        qualify(self.source, source_version=source_version)
        self.output.mkdir(parents=True, exist_ok=True)

    @property
    def snapshot(self):
        return getattr(self, "_snapshot", SNAPSHOT)

    @property
    def version(self):
        return getattr(self, "source_version", "7.1")

    def manifest(self, relative):
        return ROOT / relative.replace("7.1", self.version)

    def path(self, name):
        return self.output / name / "artifact.sqlite"

    def report(self, name):
        return load(self.output / name / "build.json")

    @property
    def metadata(self):
        return self.output / "metadata"

    def metadata_path(self, relative):
        path = Path(str(relative).replace("7.1", self.version))
        if path.is_absolute():
            path = path.relative_to(ROOT)
        if ".." in path.parts:
            raise ValueError("metadata path outside build output")
        target = self.metadata / path
        if not target.resolve().is_relative_to(self.output.resolve()):
            raise ValueError("metadata path outside build output")
        return target

    def dependency_inputs(self, *names):
        return qualify_stage_dependencies(
            getattr(self, "identity_root", ROOT), self.source, self.history,
            [(self.output / name, name) for name in names], self.snapshot,
        )

    def remaining_headroom(self):
        from genshin_lore.storage_policy import available_headroom

        used = max(0, build_allocation(self.output) - self.allocated_start)
        # External allocations count against the live volume even when there
        # is no private project ceiling. Never enlarge the initial budget.
        return available_headroom(ROOT, self.output, explicit_budget=max(0, self.available - used))

    def index_headroom(self):
        remaining = self.remaining_headroom()
        required = VACUUM_INDEX_PEAK_BYTES if getattr(self,'compact_index',False) else INDEX_BUILD_PEAK_BYTES
        if remaining < required:
            raise ValueError(
                "new stage allocations consumed required index peak headroom"
            )
        return remaining

    def task(self, name, builder, verifier, *, inputs=(), parameters=None):
        directory = self.output / name
        artifact = self.path(name)
        if (name == "research_index" and parameters and "index_jobs" in parameters
                and getattr(self, "adaptive_jobs", False)
                and directory.exists()):
            # No workers run on a resume. Reconstruct the original scheduling
            # parameter only, then verify the complete identity and all seals
            # below. Never accept an invocation as a substitute for a receipt.
            try:
                prior = load_object(directory / "invocation.json")["identity"]["parameters"]["index_jobs"]
            except (OSError, ValueError, KeyError, TypeError):
                pass  # The normal resume path records the failure.
            else:
                if type(prior) is int and prior in (1, 2, 3, 4, 6):
                    parameters = {**parameters, "index_jobs": prior}
        identity = pipeline_identity(
            getattr(self, "identity_root", ROOT),
            self.source,
            self.history,
            inputs=inputs,
            parameters={"stage": name, **(parameters or {})},
        )
        if directory.exists():
            try:
                receipt = load_object(directory / "verified.json")
                if (
                    receipt.get("contract") != RECEIPT_CONTRACT
                    or receipt.get("identity") != identity
                ):
                    raise ValueError(
                        "resume identity mismatch or incompatible old receipt: " + name
                    )
                if (
                    receipt.get("source_snapshot") != self.snapshot
                    or receipt.get("independent_verifier_completed") is not True
                    or receipt["artifact"] != seal(artifact)
                    or any(
                        Path(str(artifact) + s).exists()
                        for s in ("-wal", "-shm", "-journal")
                    )
                ):
                    raise ValueError("resume seal/sidecar drift: " + name)
                records = {
                    f: load_object(directory / f)
                    for f in ("build.json", "verify.json", "invocation.json")
                }
                if receipt.get("records") != {f: seal(directory / f) for f in records}:
                    raise ValueError("resume record integrity drift: " + name)
                if records["invocation.json"].get("identity") != identity:
                    raise ValueError("resume invocation identity mismatch: " + name)
                require_success(records["verify.json"])
                expected = records["build.json"].get("artifact", records["build.json"])
                if {k: expected.get(k) for k in ("size_bytes", "sha256")} != receipt[
                    "artifact"
                ]:
                    raise ValueError("resume build report artifact mismatch: " + name)
            except (ValueError, KeyError, OSError, TypeError) as exc:
                write(
                    directory / ("failure-" + str(time.time_ns()) + ".json"),
                    {
                        "phase": "resume",
                        "error_type": type(exc).__name__,
                        "error": str(exc),
                    },
                )
                raise ValueError(
                    "resume rejected; existing evidence preserved: "
                    + name
                    + ": "
                    + str(exc)
                ) from exc
            print("REUSE_VERIFIED", name, flush=True)
            return records["build.json"]
        directory.mkdir()
        print("BUILD", name, flush=True)
        start = time.monotonic()
        phase = "build"
        write(
            directory / "invocation.json",
            {
                "stage": name,
                "source_snapshot": self.snapshot,
                "identity": identity,
                "formal_release_accepted": False,
            },
        )
        try:
            report = builder(artifact)
            built_at = time.monotonic()
            if not isinstance(report, dict) or not report:
                raise ValueError("builder returned no report")
            write(directory / "build.json", report)
            before = seal(artifact)
            expected = report.get("artifact", report)
            if {k: expected.get(k) for k in ("size_bytes", "sha256")} != before:
                raise ValueError("builder report artifact seal mismatch")
            phase = "independent verification"
            check = verifier(artifact, report)
            verified_at = time.monotonic()
            write(directory / "verify.json", check)
            require_success(check)
            if seal(artifact) != before or any(
                Path(str(artifact) + s).exists() for s in ("-wal", "-shm", "-journal")
            ):
                raise ValueError("verification changed artifact or left sidecars")
            if (
                pipeline_identity(
                    getattr(self, "identity_root", ROOT),
                    self.source,
                    self.history,
                    inputs=inputs,
                    parameters={"stage": name, **(parameters or {})},
                )
                != identity
            ):
                raise ValueError(
                    "stage implementation or inputs changed during execution"
                )
            write(
                directory / "verified.json",
                {
                    "contract": RECEIPT_CONTRACT,
                    "identity": identity,
                    "artifact": before,
                    "source_snapshot": self.snapshot,
                    "records": {
                        f: seal(directory / f)
                        for f in ("build.json", "verify.json", "invocation.json")
                    },
                    "independent_verifier_completed": True,
                    "seconds": time.monotonic() - start,
                    "timings_seconds": {
                        "builder": built_at - start,
                        "seal_and_verifier": verified_at - built_at,
                        "post_verification_qualification": time.monotonic()
                        - verified_at,
                    },
                    "formal_release_accepted": False,
                },
            )
        except BaseException as exc:
            write(
                directory / ("failure-" + str(time.time_ns()) + ".json"),
                {"phase": phase, "error_type": type(exc).__name__, "error": str(exc)},
            )
            raise
        print("VERIFIED", name, before["size_bytes"], flush=True)
        return report

    def bind(self, relative, value):
        write(self.metadata_path(relative), value)

    def bound_scope(self, name, value):
        path = self.output / "bound-scopes" / (name + ".json")
        write(path, value)
        return path

    def runtime(self, name, family, path_in_artifact=False):
        p = self.path(name)
        r = release(p)
        return {
            "source_snapshot": self.snapshot,
            "family": family,
            "family_contract_version": r.get("family_contract_version")
            or r.get("contract"),
            "parser_build_id": r.get("parser_build_id", r.get("parser")),
            "ingest_run_id": r.get("ingest_run_id", r.get("run_id", r.get("run"))),
            "artifact": {
                **seal(p),
                **({"path_machine_local": str(p)} if path_in_artifact else {}),
            },
            "release": r,
            "product_accepted": False,
            "qualification": "local independently source-verified rebuild; no deployed artifact reused",
        }

    def core(self):
        from genshin_lore.textmap_input_cache import release_indexes

        version = getattr(self, "source_version", "7.1")
        contract = ROOT / f"manifests/m3-{version}-provider/input-contract-v1.json"
        special_contract = ROOT / f"manifests/special-core-{version}/input-contract-v1.json"
        rules = ROOT / f"manifests/special-core-{version}/historical-rules-v1.json"
        m3 = module("m3_7_1_provider_build")
        mv = module("m3_7_1_provider_verify")
        recipe = load(ROOT / f"recipes/m3-{version}-provider-mappings.json")
        for family in sorted({m["family"] for m in recipe["mappings"]}):
            self.task(
                family,
                lambda p, f=family: m3.build(self.source, f, p, contract_path=contract),
                lambda p, r, f=family: mv.verify(
                    self.source, f, p, self.output / f / "build.json", contract_path=contract
                ),
                inputs=[contract],
            )
        release_indexes()
        for m in recipe["mappings"]:
            p = self.path(m["family"])
            r = release(p)
            m["candidate_artifact"] = {**seal(p), "path_machine_local": str(p)}
            m["parser_build_id"] = r["parser_build_ids"][m["version"]]
            m["ingest_run_id"] = r["ingest_run_ids"][m["version"]]
            proof = self.output / m["family"] / "verify.json"
            m["independent_verifier_reports"] = [
                {"path": str(proof), "sha256": sha(proof)}
            ]
            if version in ("7.2", "7.3"):
                m["status"] = "SOURCE_ORACLE_VERIFIED_LOCAL_MAPPING"
        self.bind(f"manifests/m3-{version}-provider/accepted-exact-mappings-v1.json", recipe)
        special = load(ROOT / f"recipes/special-core-{version}-mappings.json")
        for m in special["mappings"]:
            family = m["family"]
            kind = (
                "special_historical"
                if m["kind"] == "HISTORICAL_SPECIAL"
                else "special_core"
            )
            builder = module(kind + "_7_1_build")
            verifier = module(kind + "_7_1_verify")
            options = {"contract_path": special_contract}
            if m["kind"] == "HISTORICAL_SPECIAL":
                options["rules_path"] = rules
            self.task(
                family,
                lambda p, f=family, b=builder, o=options: b.build(self.source, f, p, **o),
                lambda p, r, f=family, v=verifier, o=options: v.verify(self.source, f, p, **o),
                inputs=list(options.values()),
            )
            p = self.path(family)
            r = release(p)
            m["candidate_artifact"] = {**seal(p), "path_machine_local": str(p)}
            m["parser_build_id"] = r["parser_build_id"]
            m["ingest_run_id"] = r["ingest_run_id"]
            if m["kind"] == "HISTORICAL_SPECIAL":
                m["selected_primary_evidence_rows"] = r["counts"]["primary_rows"]
                m["selected_support_evidence_rows"] = r["counts"].get("support_rows", 0)
                m["selected_evidence_rows"] = m["selected_primary_evidence_rows"] + m["selected_support_evidence_rows"]
            else:
                m["selected_evidence_rows"] = r["selected_primary_rows"]
                m["selected_primary_evidence_rows"] = r["selected_primary_rows"]
                m["selected_support_evidence_rows"] = 0
            m["status"] = "ACCEPTED_EXACT_7_1_MAPPING" if version == "7.1" else "SOURCE_ORACLE_VERIFIED_LOCAL_MAPPING"
        self.bind(f"manifests/special-core-{version}/accepted-exact-mappings-v1.json", special)
        dependencies = sorted(
            {m["family"] for m in recipe["mappings"] + special["mappings"]}
        )
        self.task(
            "schema20_core",
            lambda p: module("schema20_7_1_candidate").build(
                self.source, p, include_special=True, metadata_root=self.metadata, snapshot_id=self.snapshot
            ),
            lambda p, r: module("schema20_7_1_oracle").verify(
                self.source, p, r, metadata_root=self.metadata, snapshot_id=self.snapshot
            ),
            inputs=self.dependency_inputs(*dependencies)
            + [
                self.metadata_path(
                    f"manifests/m3-{version}-provider/accepted-exact-mappings-v1.json"
                ),
                self.metadata_path(
                    f"manifests/special-core-{version}/accepted-exact-mappings-v1.json"
                ),
            ],
        )

    def character(self):
        version = getattr(self, "source_version", "7.1")
        scope = ROOT / f"manifests/character-{version}-physical-foundation/source-scope.json"
        self.task(
            "character_foundation",
            lambda p: module("character_7_1_foundation_build").build(
                self.source, scope, p
            ),
            lambda p, r: module("character_7_1_foundation_verify").verify(
                self.source, scope, p, expected_artifact=r["artifact"]
            ),
        )
        manifest = load(ROOT / ("recipes/character-foundation.json" if version == "7.1" else f"recipes/character-{version}-foundation.json"))
        foundation_report = load(self.output / "character_foundation" / "build.json")
        for key in ("parser_build_id", "ingest_run_id"):
            manifest[key] = foundation_report[key]
        manifest["artifact"] = {
            **seal(self.path("character_foundation")),
            "machine_local_path": str(self.path("character_foundation")),
        }
        manifest["local_rebuild"] = {
            "contract": "local-character-foundation-v1",
            "receipt": seal(self.output / "character_foundation" / "verified.json"),
        }
        self.bind(
            f"manifests/character-{version}-physical-foundation/immutable-runtime.json",
            manifest,
        )
        builder = module("character_7_1_successor_build")
        verifier = module("character_7_1_successor_verify")
        for role in ("text", "lore", "voice"):

            def build(p, role=role):
                manifest = self.metadata_path(
                    f"manifests/character-{version}-physical-foundation/immutable-runtime.json"
                )
                if role == "text":
                    return builder.build_text(
                        self.source,
                        self.path("character_foundation"),
                        p,
                        foundation_manifest=manifest,
                    )
                return getattr(builder, "build_" + role)(
                    self.path("character_foundation"),
                    self.path("character_text"),
                    p,
                    foundation_manifest=manifest,
                )

            self.task(
                "character_" + role,
                build,
                lambda p, r, k=role: verifier.verify(
                    k,
                    self.path("character_foundation"),
                    p,
                    source_root=self.source if k == "text" else None,
                    text_path=None if k == "text" else self.path("character_text"),
                    expected_artifact=r["artifact"],
                    foundation_manifest=self.metadata_path(
                        f"manifests/character-{version}-physical-foundation/immutable-runtime.json"
                    ),
                ),
                inputs=self.dependency_inputs(
                    "character_foundation",
                    *(["character_text"] if role != "text" else []),
                )
                + [
                    self.metadata_path(
                        f"manifests/character-{version}-physical-foundation/immutable-runtime.json"
                    )
                ],
            )

    def narrative(self):
        version = getattr(self, "source_version", "7.1")
        scope = ROOT / f"manifests/narrative-{version}/physical-scope.json"
        for family in ("npc", "dialog", "reminder"):
            self.task(
                "narrative_" + family,
                lambda p, f=family: module("narrative_7_1_build").build(
                    f, self.source, p, accounting_root(p.parent), scope_path=scope
                ),
                lambda p, r: module("narrative_7_1_verify").verify(self.source, p, r, scope_path=scope),
            )

    def simple(self):
        version = getattr(self, "source_version", "7.1")
        for name, mod, scope in (
            ("document", "document_7_1", "document-readable-7.1/source-scope.json"),
            ("gcg_card", "gcg_card_7_1", "gcg-card-7.1/scope.json"),
            ("loading_tips", "loading_tips_7_1", "loading-tips-7.1/scope.json"),
            ("mail", "mail_7_1", "mail-archive-7.1/source-scope-v1.json"),
        ):
            sp = ROOT / "manifests" / scope.replace("7.1", version)
            builder = module(mod + "_build")
            verifier = module(mod + "_verify")
            self.task(
                name,
                lambda p, b=builder, s=sp: b.build(self.source, s, p),
                lambda p, r, v=verifier, s=sp, n=name: v.verify(self.source, s, p)
                if n == "loading_tips"
                else v.verify(self.source, s, p, r),
            )

    def native_message(self):
        from genshin_lore.native_message_7_1_binding import prepare_scope, SCOPE

        inputs = self.dependency_inputs("quest_narrative", "quest_talk")
        self.bind(SCOPE, prepare_scope(self.source, self.output, self.version))
        scope = self.metadata_path(SCOPE)
        self.task(
            "native_message",
            lambda p: module("native_message_7_1_build").build(self.source, scope, p),
            lambda p, r: module("native_message_7_1_verify").verify(self.source, scope, p, r),
            inputs=inputs + [scope],
        )

    def quest(self):
        self.quest_sources()
        self.quest_followup()
        self.talk_physical()

    def quest_sources(self):
        from genshin_lore.source_versions import PINS
        scope = self.manifest("manifests/quest-talk-7.1/source-scope.json")
        qt = self.task(
            "quest_talk",
            lambda p: module("quest_talk_7_1_build").build(self.source, scope, p),
            lambda p, r: module("quest_talk_7_1_verify").verify(
                self.source, scope, p, r
            ),
        )
        qm = {
            "contract": qt["contract"],
            "status": "accepted_standalone_candidate",
            "source_snapshot": self.snapshot,
            "source_commit": self.snapshot.split(":")[2],
            "source_tree": PINS[self.version][1],
            "parser_build_id": qt["parser_build_id"],
            "ingest_run_id": qt["ingest_run_id"],
            "artifact": seal(self.path("quest_talk")),
            "local_artifact_path": str(self.path("quest_talk")),
            "product_accepted": False,
            "qualification": "local independently source-verified rebuild, not formal release",
        }
        qmp = self.metadata_path("manifests/quest-talk-7.1/standalone-candidate.json")
        self.bind("manifests/quest-talk-7.1/standalone-candidate.json", qm)
        bn = importlib.import_module("scripts.builders.quest_narrative")
        vn = importlib.import_module("scripts.validators.quest_narrative")
        self.task(
            "quest_narrative",
            lambda p: bn.build(self.source, p, self.path("quest_talk"), str(qmp)),
            lambda p, r: vn.verify(
                self.source,
                p,
                self.output / "quest_narrative/build.json",
                self.path("quest_talk"),
                qmp,
            ),
            inputs=self.dependency_inputs("quest_talk") + [qmp],
        )

    def quest_followup(self):
        qmp = self.metadata_path("manifests/quest-talk-7.1/standalone-candidate.json")
        self.native_message()
        if self.history is None:
            raise ValueError(
                "--historical-source required for the original Review field-continuity oracle"
            )
        br = importlib.import_module("scripts.builders.quest_review")
        vr = importlib.import_module("scripts.validators.quest_review")
        self.task(
            "quest_review",
            lambda p: br.build(self.source, p, qmp, self.path("quest_talk")),
            lambda p, r: vr.verify(
                self.source,
                p,
                self.output / "quest_review/build.json",
                qmp,
                self.path("quest_talk"),
                self.history,
            ),
            inputs=self.dependency_inputs("quest_talk") + [qmp],
        )
        components = {}
        for name in ("quest_narrative", "quest_review"):
            p = self.path(name)
            r = release(p)
            components[name + "_archive"] = {
                "acceptance_status": "PHYSICAL_FOUNDATION_ACCEPTED",
                "source_snapshot": self.snapshot,
                "product_accepted": False,
                "artifact": {**seal(p), "path_machine_local": str(p)},
                **{k: r[k] for k in ("contract", "parser_build_id", "ingest_run_id")},
            }
        self.bind(
            "manifests/quest-derived-7.1/standalone-candidates-v1.json",
            {
                "components": components,
                "qualification": "local source-oracle passed; not current authority",
            },
        )
        b = importlib.import_module("scripts.builders.quest_review_binding_v2")
        v = importlib.import_module("scripts.validators.quest_review_binding_v2")
        manifest = self.metadata_path(
            "manifests/quest-derived-7.1/standalone-candidates-v1.json"
        )
        self.task(
            "quest_review_binding",
            lambda p: b.build(self.source, p, manifest_path=manifest),
            lambda p, r: v.verify(
                self.source,
                p,
                self.output / "quest_review_binding/build.json",
                manifest_path=manifest,
            ),
            inputs=self.dependency_inputs("quest_narrative", "quest_review")
            + [manifest],
        )

    def talk_physical(self):
        b = module("talk_physical_7_1")
        self.task(
            "talk_physical",
            lambda p: b.build(
                self.source, self.path("quest_talk"), seal(self.path("quest_talk")), p, snapshot_id=self.snapshot
            ),
            lambda p, r: importlib.import_module(
                "scripts.validators.talk_physical"
            ).verify(self.source, p, self.path("quest_talk"), seal(p), snapshot_id=self.snapshot),
            inputs=self.dependency_inputs("quest_talk"),
        )

    def codex(self):
        b = importlib.import_module("scripts.builders.codexquest")
        v = importlib.import_module("scripts.validators.codexquest")
        mapping = self.metadata_path(
            "manifests/special-core-7.1/accepted-exact-mappings-v1.json"
        )
        self.task(
            "codexquest",
            lambda p: b.build(
                self.source, p, mapping, self.path("quest_codex_archive")
            ),
            lambda p, r: v.verify(
                self.source,
                p,
                self.output / "codexquest/build.json",
                mapping,
                self.path("quest_codex_archive"),
            ),
            inputs=self.dependency_inputs("quest_codex_archive") + [mapping],
        )

    def r0(self):
        b = module("batch_m3_physical")
        from genshin_lore.source_versions import r0_identity, R0_IMPLEMENTATION_PATHS
        implementation = {path:sha(ROOT/path) for path in R0_IMPLEMENTATION_PATHS} if getattr(self,"source_version","7.1") != "7.1" else {}
        parser, run = r0_identity(self.snapshot, implementation)

        def build(path):
            report = b.build_r0_artifact(
                self.source,
                path,
                repo_root=accounting_root(path.parent),
                snapshot_id=self.snapshot,
                parser_build_id=parser,
                ingest_run_id=run,
                artifact_limit_bytes=6 * 1024**3,
                compact_storage=True,
            )
            # Adapt R0's native report; task still compares this declared seal
            # to actual bytes and requires the independent source verifier.
            return {
                **report,
                "artifact": {
                    "size_bytes": report["artifact_size_bytes"],
                    "sha256": report["artifact_sha256"],
                },
            }

        self.task(
            "r0",
            build,
            lambda p, r: script_verify(
                "validators/source_archive.py",
                (
                    "--source",
                    self.source,
                    "--source-version",
                    getattr(self,"source_version","7.1"),
                    "--artifact",
                    p,
                    "--output",
                    p.parent / "source-oracle.json",
                ),
                p.parent / "source-oracle.json",
            ),
            parameters={'r0_storage':'file-bound-sha256-bytes-v2'},
        )

    def readable(self):
        inputs = self.dependency_inputs("r0", "document")
        relative = "manifests/document-readable-7.1/source-scope.json"
        value = load(self.manifest(relative))
        value["r0_dependency"].update(**seal(self.path("r0")), ingest_run_id=self.report("r0")["ingest_run_id"])
        value["r0_dependency"].pop("status", None)
        self.bind(relative, value)
        scope = self.metadata_path(relative)
        self.task(
            "readable",
            lambda p: module("readable_7_1_build").build(
                self.source,
                scope,
                p,
                self.path("r0"),
                self.path("document"),
                self.report("document"),
            ),
            lambda p, r: module("readable_7_1_verify").verify(
                self.source,
                scope,
                p,
                self.path("r0"),
                self.path("document"),
                self.report("document"),
                r,
            ),
            inputs=inputs + [scope],
        )
        inputs = self.dependency_inputs("r0")
        relative = "manifests/direct-text-7.1/subtitle-scope.json"
        value = load(self.manifest(relative))
        actual = seal(self.path("r0"))
        value["r0_dependency"].update(
            artifact_size_bytes=actual["size_bytes"], artifact_sha256=actual["sha256"], run=self.report("r0")["ingest_run_id"]
        )
        self.bind(relative, value)
        scope = self.metadata_path(relative)

        def verify_subtitle(p, r):
            rel = release(p)
            runtime = self.bound_scope(
                "subtitle-runtime",
                {
                    "artifact": seal(p),
                    "counts": rel["counts"],
                    "release": rel,
                    "qualification": "proposed local binding; independent verification still required",
                },
            )
            return module("direct_text_7_1_verify").verify_subtitle(
                self.source, scope, p, self.path("r0"), runtime_manifest_path=runtime
            )

        self.task(
            "subtitle",
            lambda p: module("direct_text_7_1_build").build_subtitle(
                self.source, scope, p, self.path("r0")
            ),
            verify_subtitle,
            inputs=inputs + [scope],
        )

    def events(self):
        self._event_archives()
        self.event_quest()
        self._event_selections()

    def event_sources(self):
        self._event_archives()
        self._event_selections()

    def _event_archives(self):
        if self.history is None:
            raise ValueError(
                "--historical-source required by the original Event field-continuity oracles"
            )
        for number, mod in (
            (10, "event_legacy_7_1"),
            (11, "event_successor_7_1"),
            (14, "event_tps_7_1"),
            (17, "event_native_text_7_1"),
        ):
            name = "event_" + str(number)
            filename = (
                "native-text-wave-scope-v1.json"
                if number == 17
                else f"component-{number}-scope-v1.json"
            )
            sp = self.manifest("manifests/event-narrative-7.1") / filename
            b = module(mod + "_build")
            v = module(mod + "_verify")
            self.task(
                name,
                lambda p, b=b, s=sp: b.build(self.source, s, p),
                lambda p, r, v=v, s=sp, n=number: v.verify(self.source, s, p, r)
                if n == 17
                else v.verify(self.source, self.history, s, p, r),
            )

    def event_quest(self):
        qt_path = self.metadata_path(
            "manifests/quest-talk-7.1/standalone-candidate.json"
        )
        qt = load(qt_path)
        scope = load(self.manifest("manifests/event-narrative-7.1/component-12-scope-v1.json"))
        scope["talk_candidate_namespace"].update(
            contract=qt["contract"],
            accepted_manifest_sha256=sha(qt_path),
            artifact=qt["artifact"],
            parser=qt["parser_build_id"],
            run=qt["ingest_run_id"],
        )
        b = module("event_filmfest_7_1_build")
        scope["talk_candidates"] = b.discover_target_candidates(
            self.source, self.path("quest_talk"), scope, qt_manifest_path=qt_path
        )
        sp = self.bound_scope("event12", scope)
        self.task(
            "event_12",
            lambda p: b.build(
                self.source, sp, self.path("quest_talk"), p, qt_manifest_path=qt_path
            ),
            lambda p, r: module("event_filmfest_7_1_verify").verify(
                self.source,
                self.history,
                sp,
                self.path("quest_talk"),
                p,
                qt_manifest_path=qt_path,
            ),
            inputs=self.dependency_inputs("quest_talk") + [qt_path, sp],
        )

    def _event_selections(self):
        sp = self.manifest("manifests/event-narrative-7.1/component-15-scope-v1.json")
        self.task(
            "event_15",
            lambda p: module("event_photo_echo_7_1_build").build(self.source, sp, p),
            lambda p, r: module("event_photo_echo_7_1_verify").verify(
                self.source, sp, p, r, {}
            ),
        )
        sp = self.manifest("manifests/event-narrative-7.1/component-13-physical-scope-v1.json")
        self.task(
            "event_13",
            lambda p: module("event13_7_1_physical").build(self.source, sp, p),
            lambda p, r: module("event13_7_1_physical_verify").verify(
                self.source, sp, p
            ),
        )
        for n in (13, 15):
            self.bind(
                f"manifests/event-narrative-7.1/component-{n}-physical-runtime-v1.json"
                if n == 13
                else "manifests/event-narrative-7.1/component-15-runtime-v1.json",
                self.runtime("event_" + str(n), "event_narrative_archive", True),
            )
        families = {
            f: {
                "artifact": {
                    **seal(self.path("narrative_" + f)),
                    "path_machine_local": str(self.path("narrative_" + f)),
                },
                "release": release(self.path("narrative_" + f)),
            }
            for f in ("npc", "dialog", "reminder")
        }
        self.bind("manifests/narrative-7.1/runtime.json", {"families": families})
        scope = load(
            self.manifest("manifests/event-narrative-7.1/component-16-18-physical-scope-v1.json")
        )
        for key, name, manifest in (
            (
                "event15_photo",
                "event_15",
                "manifests/event-narrative-7.1/component-15-runtime-v1.json",
            ),
            ("dialog", "narrative_dialog", "manifests/narrative-7.1/runtime.json"),
            ("reminder", "narrative_reminder", "manifests/narrative-7.1/runtime.json"),
        ):
            scope["accepted_inputs"][key].update(
                path_machine_local=str(self.path(name)),
                **seal(self.path(name)),
                runtime_manifest=str(self.metadata_path(manifest)),
                runtime_manifest_sha256=sha(self.metadata_path(manifest)),
                release=release(self.path(name)),
            )
        sp = self.bound_scope("event16-18", scope)
        for n in (16, 18):
            self.task(
                "event_" + str(n),
                lambda p, n=n: module("event16_18_7_1_selection").build(
                    self.source, sp, str(n), p
                ),
                lambda p, r: module("event16_18_7_1_selection_verify").verify(
                    self.source, sp, p
                ),
                inputs=self.dependency_inputs(
                    "event_15", "narrative_dialog", "narrative_reminder"
                )
                + [sp],
            )
        self.bind(
            "manifests/event-narrative-7.1/component-16-physical-runtime-v1.json",
            self.runtime("event_16", "event_narrative_archive", True),
        )

    def native(self):
        self.native_base()
        self.native_successor()
        self.native_high_value()

    def native_base(self):
        scope = self.manifest("manifests/native-archive-7.1/bulk-scope.json")
        self.task(
            "native_bulk",
            lambda p: module("native_bulk_7_1_build").build(self.source, scope, p),
            lambda p, r: module("native_bulk_7_1_verify").verify(self.source, scope, p),
        )
        self.bind(
            "manifests/native-archive-7.1/bulk-runtime.json",
            self.runtime("native_bulk", "native_archive"),
        )
        self.bind(
            "manifests/native-archive-7.1/message-runtime-v1.json",
            self.runtime("native_message", "native_archive"),
        )
        sp = self.output / "bound-scopes/native-book-music.json"
        if not sp.exists():
            env = {**os.environ, "PYTHONPATH": str(ROOT / "src")}
            subprocess.run(
                [
                    sys.executable,
                    "-X", "utf8",
                    str(ROOT / "scripts/maintenance/native_book_music_scope.py"),
                    "--source",
                    str(self.source),
                    "--source-version",
                    self.version,
                    "--message-artifact",
                    str(self.path("native_message")),
                    "--message-runtime",
                    str(
                        self.metadata_path(
                            "manifests/native-archive-7.1/message-runtime-v1.json"
                        )
                    ),
                    "--output",
                    str(sp),
                ],
                env=env,
                cwd=ROOT,
                check=True,
            )
        self.task(
            "native_book_music",
            lambda p: module("native_book_music_7_1_build").build(self.source, sp, p),
            lambda p, r: module("native_book_music_7_1_verify").verify(
                self.source,
                sp,
                p,
                self.path("native_message"),
                message_runtime_path=self.metadata_path(
                    "manifests/native-archive-7.1/message-runtime-v1.json"
                ),
            ),
            inputs=self.dependency_inputs("native_message")
            + [
                sp,
                self.metadata_path(
                    "manifests/native-archive-7.1/message-runtime-v1.json"
                ),
            ],
        )
        scope = load(self.manifest("manifests/native-archive-7.1/aux-quest-scope-v1.json"))
        ext, deps = module("native_aux_quest_7_1_verify").expected_external(
            self.source,
            self.path("quest_narrative"),
            self.path("native_bulk"),
            metadata_root=self.metadata, source_version=self.version,
        )
        scope.update(external_candidates=ext, dependencies=deps)
        scope["main_quest_reconciliation"].update(
            accepted_parser=deps["quest_narrative"]["parser"],
            accepted_run=deps["quest_narrative"]["run"],
        )
        sp = self.bound_scope("native-aux-quest", scope)
        self.task(
            "native_aux_quest",
            lambda p: module("native_aux_quest_7_1_build").build(self.source, sp, p),
            lambda p, r: module("native_aux_quest_7_1_verify").verify(
                self.source,
                sp,
                p,
                self.path("quest_narrative"),
                self.path("native_bulk"),
                metadata_root=self.metadata,
            ),
            inputs=self.dependency_inputs("quest_narrative", "native_bulk")
            + [
                sp,
                *module("native_aux_quest_7_1_verify").dependency_manifests(
                    self.metadata, self.version
                ),
            ],
        )

    def native_successor(self):
        binding = load(ROOT / "recipes/event13-snez-binding.json")
        r = release(self.path("event_13"))
        with sqlite3.connect(self.path("event_13")) as db:
            binding["occurrences"] = [
                {"ordinal": o, "pointer": p, "raw_sha256": s, "target_occurrence_id": i}
                for i, o, p, s in db.execute(
                    "SELECT id,ordinal,pointer,raw_sha256 FROM physical_row WHERE source_path=? ORDER BY ordinal",
                    (binding["source_path"],),
                )
            ]
        binding.update(
            contract=binding["contract"].replace("7.1", self.version),
            snapshot=self.snapshot,
            target_artifact={
                **seal(self.path("event_13")),
                "path_machine_local": str(self.path("event_13")),
            },
            target_parser=r["parser_build_id"],
            target_run=r["ingest_run_id"],
        )
        if self.version == "7.3":
            binding.update(target_contract=r["contract"], source_scope_sha256=r["scope_sha256"])
        self.bind(
            "manifests/event-narrative-7.1/component-13-snez-physical-binding-v1.json",
            binding,
        )
        scope = load(self.manifest("manifests/native-archive-7.1/successor-scope-v1.json"))
        scope["event13_snez_binding"] = str(
            self.metadata_path(scope["event13_snez_binding"])
        )
        scope["event13_snez_binding_sha256"] = sha(Path(scope["event13_snez_binding"]))
        sp = self.bound_scope("native21", scope)
        self.task(
            "native_successor",
            lambda p: module("native21_7_1_build").build(
                self.source, sp, p, metadata_root=self.metadata
            ),
            lambda p, r: module("native21_7_1_verify").verify(
                self.source, sp, p, metadata_root=self.metadata
            ),
            inputs=self.dependency_inputs(
                "event_13", "quest_narrative", "narrative_npc", "quest_talk"
            )
            + [sp, *module("native21_7_1_build").dependency_manifests(self.metadata, self.version)],
        )

    def native_high_value(self):
        scope = load(self.manifest("manifests/native-archive-7.1/high-value-scope-v1.json"))
        event_path = self.metadata_path(
            "manifests/event-narrative-7.1/component-16-physical-runtime-v1.json"
        )
        event = load(event_path)
        with sqlite3.connect(self.path("event_16")) as db:
            scope["event16_reuse_targets"] = [
                {
                    "source_path": path,
                    "source_pointer": pointer,
                    "ordinal": o,
                    "raw_sha256": s,
                    "target_occurrence_id": rid,
                }
                for rid, path, pointer, o, s in db.execute(
                    "SELECT id,source_path,pointer,ordinal,raw_sha256 FROM selected_occurrence WHERE source_kind='talk_excel_support' ORDER BY ordinal,id"
                )
            ]
        scope.update(
            event16_artifact=event["artifact"],
            event16_parser=event["parser_build_id"],
            event16_run=event["ingest_run_id"],
            event16_manifest_sha256=sha(event_path),
        )
        sp = self.bound_scope("native26", scope)
        self.task(
            "native_high_value",
            lambda p: module("native26_7_1_physical").build(
                self.source, sp, p, metadata_root=self.metadata
            ),
            lambda p, r: module("native26_7_1_verify").verify(
                self.source, sp, p, metadata_root=self.metadata
            ),
            inputs=self.dependency_inputs("event_16", "quest_talk")
            + [
                sp,
                *module("native26_7_1_physical").dependency_manifests(self.metadata, self.version),
            ],
        )

    def index(self):
        """Rebind the existing full projector/oracle to THIS rebuild only."""
        builder = importlib.import_module("scripts.builders.research_dataset")
        caps = load(ROOT / "recipes/capability-names.json")
        components = []
        bindings = {"provenance_artifact": str(self.path("r0")), "artifacts": {}}
        names = {
            "codexquest_archive": "codexquest",
            "document_archive": "document",
            "readable_archive": "readable",
            "quest_narrative_archive": "quest_narrative",
            "quest_review_archive": "quest_review",
            "quest_talk_physical": "quest_talk",
            "loading_tips": "loading_tips",
            "mail_narrative": "mail",
            "event_native_text_17": "event_17",
            "native_successor_physical": "native_successor",
            "native_high_value_physical": "native_high_value",
        }

        capability_sources = []
        for cap in caps["capabilities"]:
            cid = cap["capability_id"]
            if cid.startswith("character_"):
                continue
            name = names.get(cid, cid)
            if cid.startswith(("event_narrative_", "event_physical_")):
                name = "event_" + cid.rsplit("_", 1)[1]
            capability_sources.append((cap, name))
        character_roles = ("foundation", "text", "lore", "voice")
        extra_sources = (
            (
                "quest_review_binding",
                "7.1-quest-review-binding",
                "quest_review_archive",
                "quest_review_binding",
            ),
            ("gcg_card", "7.1-gcg-card", "gcg_card_archive", "formal_compatible"),
            ("subtitle", "7.1-subtitle", "subtitle_archive", "formal_compatible"),
            (
                "talk_physical",
                "7.1-talk-physical",
                "talk_physical_archive",
                "talk_physical",
            ),
        )
        # Qualify the whole set before any component metadata is used. The
        # second check at task entry takes a fresh inventory after binding.
        self.dependency_inputs(
            "schema20_core", *(name for _, name in capability_sources),
            *("character_" + role for role in character_roles),
            *(name for name, *_ in extra_sources),
        )

        def component(name, key, family, contract, adapter, **extra):
            receipt = self.output / name / "verified.json"
            r = release(self.path(name)) if name != "schema20_core" else {}
            key = key.replace("7.1", self.version)
            c = {
                "source_key": key,
                "family": family,
                "contract": contract,
                "parser": r.get(
                    "parser_build_id",
                    r.get("parser", "assembly-only-not-evidence-parser"),
                ),
                "run": r.get(
                    "ingest_run_id",
                    r.get("run_id", r.get("run", "assembly-only-not-evidence-run")),
                ),
                "adapter": adapter,
                "artifact": seal(self.path(name)),
                # Bind the exact receipt bytes from this output, independent
                # of the drive on which a private runtime copy is installed.
                "runtime_manifest": (Path("..") / name / "verified.json").as_posix(),
                "runtime_manifest_sha256": sha(receipt),
                "limitations": [
                    "declared source scope only; physical candidates are not logical ownership"
                ],
                **extra,
            }
            components.append(c)
            bindings["artifacts"][key] = str(self.path(name))

        component(
            "schema20_core",
            "schema20-core-7.1",
            "schema20_core",
            f"schema20-{self.version}-core33-materialization-v1",
            "core33",
        )
        for cap, name in capability_sources:
            cid = cap["capability_id"]
            r = release(self.path(name))
            contract = cap["contract"] if self.version == "7.1" else r.get("family_contract_version", r.get("contract"))
            if self.version in ("7.2", "7.3") and cid == "event_narrative_15":
                cap["limitations"] = [*cap["limitations"], "Photograph root/page selectors disagree: 24 source-selected physical positions are a bounded union, not proven logical activity/order equivalence"]
            if cid.startswith("event_physical_"):
                contract = r["contract"]
            component(
                name,
                "7.1-" + cid,
                "quest_talk_pilot" if cid == "quest_talk_physical" else cap["family"],
                contract,
                cid if cid in builder.SPECS else "formal_compatible",
                registered_capability_id=cid,
                limitations=cap["limitations"],
            )
        for role in character_roles:
            r = release(self.path("character_" + role))
            component(
                "character_" + role,
                "7.1-character-" + role,
                "character_archive",
                r["contract"],
                "character_" + role
                if role in ("foundation", "text")
                else "dependency_only",
                derived_role=role,
            )
        for name, key, family, adapter in extra_sources:
            r = release(self.path(name))
            component(
                name,
                key,
                family,
                r.get("contract", r.get("family_contract_version")),
                adapter,
            )
        if len(components) != 35:
            raise ValueError("35 exact input denominator changed")
        bundle = {
            "contract": f"candidate-{self.version}-complete-product-bundle-v1",
            "status": "local_source_verified_rebuild",
            "product_accepted": False,
            "corpus_complete": False,
            "snapshot": self.snapshot,
            "core_provider_contracts_materialized": 33,
            "components": components,
            "historical_contract_gaps": 8,
            "historical_component_gap_records": 12,
        }
        bp = self.metadata_path(
            "manifests/product/candidate-7.1-complete-bundle-v1.json"
        )
        write(bp, bundle)
        manifest = {
            "corpus_ref": f"candidate-{self.version}-high-value-v1",
            "status": "candidate",
            "adapter_registry": "research-explicit-adapters-v2",
            "candidate_adapter_revision": builder.VERSION,
            "adapter_implementation_sha256": {
                p.name: sha(p)
                for p in sorted(
                    (ROOT / "src/genshin_lore").glob("research71_candidate_*.py")
                )
                if p.stem != "research71_candidate_query"
            },
            "snapshot": {"id": self.snapshot, "version": self.version},
            "product_bundle": {
                "path": str(bp.relative_to(self.metadata)),
                "sha256": sha(bp),
                "product_accepted": False,
            },
            "provenance_dependency": seal(self.path("r0")),
            "components": components,
            "outer_corpus_complete": False,
            "terminal_unresolved": [
                "historical semantic gaps retained",
                "snapshot existence is not first release evidence",
            ],
        }
        cp = self.metadata_path("manifests/research/candidate-7.1-complete-v1.json")
        write(cp, manifest)
        write(self.output / "complete-bindings.json", bindings)
        reports = self.output / "index-oracles"
        reports.mkdir(exist_ok=True)
        # The independently verified complete source rowsets are checked by
        # the original builder before publishing its deterministic index.
        # The initial whole-project headroom already includes any resume inputs.
        # Deduct only this invocation's new owned bytes, never count them twice.
        remaining = self.index_headroom()
        overlap = getattr(self, "overlap_embeddings", False) and not (self.output / "semantic").exists()
        index_jobs = getattr(self, "index_jobs", 1)
        self.task(
            "research_index",
            lambda p: builder.build(
                manifest, bindings, p, remaining, corpus_path=cp, reports_dir=reports,
                compact=getattr(self,'compact_index',False), index_jobs=index_jobs,
                **({"on_committed_texts": self.start_embeddings} if overlap else {}),
            ),
            lambda p, r: load(reports / ("index-final-image-oracle-" + p.stem + ".json")),
            inputs=self.dependency_inputs(
                *[p.parent.name for p in map(Path, bindings["artifacts"].values())]
            )
            + [cp, self.output / "complete-bindings.json"],
            parameters={'compact_index':getattr(self,'compact_index',False), 'index_jobs': index_jobs},
        )
        index = self.path("research_index")
        with sqlite3.connect(index) as db:
            counts = {
                t: db.execute("SELECT COUNT(*) FROM " + t).fetchone()[0]
                for t in (
                    "source_artifact",
                    "adapter_coverage",
                    "research_container",
                    "research_text",
                    "research_relation",
                    "research_candidate",
                )
            }
        profile = {
            "status": "accepted",
            "status_meaning": "legacy prepublication gate, NOT deployed release acceptance",
            "corpus_ref": manifest["corpus_ref"],
            "corpus_manifest": str(cp.relative_to(self.metadata)),
            "evidence_product_bundle": str(bp.relative_to(self.metadata)),
            "evidence_product_bundle_sha256": sha(bp),
            "product_accepted": False,
            "full_research_7_1_accepted": False,
            "qualification_scope": f"local_{self.version}_candidate_only",
            "candidate_runtime_sha256": sha(
                ROOT / "src/genshin_lore/research71_candidate_query.py"
            ),
            "derived_index": {**seal(index), "counts": counts},
        }
        pp = self.metadata_path(
            "manifests/research/candidate-7.1-complete-profile-v1.json"
        )
        write(pp, profile)
        self.bind("manifests/research-7.1/7.1-capability-registry-v1.json", {
            "snapshot": self.snapshot,
            "capabilities": capability_descriptions(caps, self.version),
            "qualification": "local source-oracle verified inputs; not formal product/release acceptance",
        })
        paths = (
            "src/genshin_lore/narrative_assistant_7_1.py",
            "src/genshin_lore/research71_preview_server.py",
            "src/genshin_lore/research71_unified.py",
        )
        self.bind(
            "manifests/research/candidate-7.1-agent-runtime-v2.json",
            {
                "contract": "research71-unified-agent-runtime-v1",
                "status": "local_candidate_qualification",
                "snapshot": self.snapshot,
                "product_accepted": False,
                "full_research_7_1_accepted": False,
                "legacy_fallback": False,
                "implementation_sha256": {p: sha(ROOT / p) for p in paths},
                "corpus_manifest_sha256": sha(cp),
                "candidate_profile_sha256": sha(pp),
            },
        )
        config_name = (
            "runtime-config.literal.json"
            if getattr(self, "with_semantic", False)
            else "runtime-config.json"
        )
        write(
            self.output / config_name,
            {
                "corpus": str(cp.relative_to(self.output)),
                "profile": str(pp.relative_to(self.output)),
                "bindings": "complete-bindings.json",
                "index": str(index.relative_to(self.output)),
            },
        )
        from scripts.serve import smoke

        write(
            self.output / "runtime-smoke.json",
            smoke(self.output / config_name),
        )

    def semantic_settings(self):
        from importlib.metadata import version
        from scripts.builders import semantic as builder

        recipe = ROOT / ("recipes/semantic-input.json" if self.version == "7.1"
                         else f"recipes/semantic-input-{self.version}.json")
        parameters = {
            "stage": "semantic",
            "embedding_threads": getattr(self, "embedding_threads", None) or builder.default_embedding_threads(),
            "dependencies": {
                n: version(n) for n in ("fastembed", "onnxruntime", "hnswlib", "numpy")
            },
        }
        return recipe, parameters, sorted(p for p in self.model_cache.rglob("*") if p.is_file())

    def start_embeddings(self, db):
        """Keep work private until the source oracles and index seal have passed."""
        if not _parallel_memory_available():
            # semantic() also supports computing the same sealed windows after
            # the index closes. Do not keep ONNX resident during verification.
            print("DEFER embedding inference until index publication (memory pressure)", flush=True)
            return
        from scripts.builders.semantic import PendingEmbeddings

        recipe, parameters, files = self.semantic_settings()
        self.embedding_identity = pipeline_identity(
            ROOT, self.source, self.history, inputs=[recipe, *files], parameters=parameters,
        )
        self.pending_embeddings = PendingEmbeddings(
            db, recipe, self.model_cache, parameters["embedding_threads"],
        )

    def semantic(self):
        """Build and qualify a derived overlay; leave literal evidence untouched."""
        from scripts.builders import semantic as builder
        from scripts.validators.semantic import verify

        directory = self.output / "semantic"
        index = self.path("research_index")
        literal_profile = self.metadata_path(
            "manifests/research/candidate-7.1-complete-profile-v1.json"
        )
        corpus = self.metadata_path("manifests/research/candidate-7.1-complete-v1.json")
        recipe, parameters, files = self.semantic_settings()
        embedding_threads = parameters["embedding_threads"]
        pending = getattr(self, "pending_embeddings", None)
        if pending is not None and self.embedding_identity != pipeline_identity(
            ROOT, self.source, self.history, inputs=[recipe, *files], parameters=parameters,
        ):
            raise ValueError("semantic implementation, recipe, model or environment changed during overlap")
        builder.check_model(self.model_cache)
        scope = builder.make_scope(index, load(literal_profile)["corpus_ref"], recipe)
        scope_path = self.output / "semantic-input.json"
        write(scope_path, scope)
        inputs = self.dependency_inputs("research_index") + [
            literal_profile,
            scope_path,
            recipe,
        ]
        inputs += files
        identity = pipeline_identity(
            ROOT,
            self.source,
            self.history,
            inputs=inputs,
            parameters=parameters,
        )
        names = (
            "metadata.sqlite",
            "index.hnsw",
            "vectors.npy",
            "lexicon.sqlite",
            "scope.json",
            "build.json",
            "verify.json",
            "invocation.json",
        )
        if directory.exists():
            receipt = load_object(directory / "verified.json")
            if (
                receipt.get("identity") != identity
                or receipt.get("contract") != "local-semantic-stage-v1"
                or receipt.get("independent_verifier_completed") is not True
            ):
                raise ValueError(
                    "semantic resume identity mismatch; prior records preserved"
                )
            if receipt.get("files") != {n: seal(directory / n) for n in names}:
                raise ValueError("semantic resume artifact/report drift")
            require_success(load_object(directory / "verify.json"))
            require_success(verify(index, directory))
            report = load(directory / "build.json")
        else:
            try:
                remaining = self.remaining_headroom()
                report = builder.build(
                    index,
                    directory,
                    self.model_cache,
                    scope_path=scope_path,
                    available_allocated_bytes=remaining,
                    embedding_threads=embedding_threads,
                    **({"pending": pending} if pending is not None else {}),
                )
                write(
                    directory / "invocation.json",
                    {"identity": identity, "formal_release_accepted": False},
                )
                checked = verify(index, directory)
                write(directory / "verify.json", checked)
                require_success(checked)
                if (
                    pipeline_identity(
                        ROOT,
                        self.source,
                        self.history,
                        inputs=inputs,
                        parameters=identity["parameters"],
                    )
                    != identity
                ):
                    raise ValueError(
                        "semantic inputs or implementation changed during build"
                    )
                write(
                    directory / "verified.json",
                    {
                        "contract": "local-semantic-stage-v1",
                        "identity": identity,
                        "files": {n: seal(directory / n) for n in names},
                        "independent_verifier_completed": True,
                        "formal_release_accepted": False,
                    },
                )
            except BaseException as exc:
                if directory.exists():
                    write(
                        directory / ("failure-" + str(time.time_ns()) + ".json"),
                        {"error": str(exc), "error_type": type(exc).__name__},
                    )
                raise
        # New files, not an in-place rewrite of the qualified literal profile.
        profile = load(literal_profile)
        profile["semantic_discovery"] = report["config"]
        profile["runtime_qualification"] = (
            f"manifests/research/candidate-{self.version}-semantic-agent-runtime-v1.json"
        )
        profile_path = self.metadata_path(
            "manifests/research/candidate-7.1-semantic-profile-v1.json"
        )
        write(profile_path, profile)
        qualification = load(
            self.metadata_path("manifests/research/candidate-7.1-agent-runtime-v2.json")
        )
        qualification["candidate_profile_sha256"] = sha(profile_path)
        write(self.metadata_path(profile["runtime_qualification"]), qualification)
        bindings = load(self.output / "complete-bindings.json")
        bindings["semantic_discovery"] = {
            **{
                k: str(directory / n)
                for k, n in (
                    ("metadata", "metadata.sqlite"),
                    ("hnsw", "index.hnsw"),
                    ("lexicon", "lexicon.sqlite"),
                )
            },
            "model_cache": str(self.model_cache),
        }
        write(self.output / "semantic-bindings.json", bindings)
        config = {
            "corpus": str(corpus.relative_to(self.output)),
            "profile": str(profile_path.relative_to(self.output)),
            "bindings": "semantic-bindings.json",
            "index": str(index.relative_to(self.output)),
        }
        semantic_config = self.output / "runtime-config.semantic.json"
        write(semantic_config, config)
        from scripts.serve import smoke

        write(
            self.output / "runtime-smoke.semantic.json",
            smoke(semantic_config),
        )
        from scripts.runtime_config import activate_generated_config

        activate_generated_config(
            self.output,
            config,
            expected_previous={
                **config,
                "profile": str(literal_profile.relative_to(self.output)),
                "bindings": "complete-bindings.json",
            },
        )


def _parallel_memory_available():
    free = available_memory()
    return free is None or free >= PARALLEL_MIN_BYTES


def _current_limits(ceiling):
    workers, _, cache = build_limits(os.cpu_count(), available_memory())
    return min(ceiling, workers), cache


def _parallel_sources(job, workers, start_worker, slots):
    """Fixed full-build dependencies. Never infer scheduler edges from names."""
    # All children use isolated reader state. Only core needs the TextMap
    # cache. The large index and embedding steps stay outside this pool.
    # This insertion order also sets priority among ready tasks. Start the
    # longer fan-out chains first and leave short leaf checks to fill gaps.
    prerequisites = {
        "r0": (),
        "quest_sources": (),
        "core": (),
        "narrative": (),
        "event_sources": ("narrative",),
        "quest_followup": ("quest_sources",),
        "native_high_value": ("event_sources", "quest_sources"),
        "codex": ("core",),
        "native_base": ("quest_followup",),
        "simple": (),
        "character": (),
        "readable": ("r0", "simple"),
        "talk_physical": ("quest_sources",),
        "event_quest": ("quest_sources",),
        "native_successor": ("event_sources", "quest_followup"),
    }
    outputs = {
        "r0": ("r0",),
        "quest_sources": ("quest_talk", "quest_narrative"),
        "quest_followup": ("native_message", "quest_review", "quest_review_binding"),
        "talk_physical": ("talk_physical",),
        "core": ("schema20_core", "quest_codex_archive"),
        "narrative": ("narrative_npc", "narrative_dialog", "narrative_reminder"),
        "event_sources": tuple(f"event_{n}" for n in (10, 11, 13, 14, 15, 16, 17, 18)),
        "event_quest": ("event_12",),
        "native_base": ("native_bulk", "native_book_music", "native_aux_quest"),
        "native_successor": ("native_successor",),
        "native_high_value": ("native_high_value",),
        "simple": ("document", "gcg_card", "loading_tips", "mail"),
        "readable": ("readable", "subtitle"),
        "codex": ("codexquest",),
        "character": ("character_foundation", "character_text", "character_lore", "character_voice"),
    }
    ready = set()
    throttled = False
    started = time.monotonic()
    adaptive = getattr(job, "adaptive_jobs", False)
    budget = 0 if adaptive else slots
    while len(ready) < len(prerequisites):
        for stage, entry in workers.items():
            if stage in ready:
                continue
            worker = entry["process"]
            code = worker.poll()
            if code is None:
                continue
            entry["observed_finish_seconds"] = time.monotonic() - started
            if code:
                raise subprocess.CalledProcessError(code, worker.args)
            # Exit status does not certify data. Check current v3 receipts,
            # reports, implementation, inputs, artifacts and SQLite sidecars.
            job.dependency_inputs(*outputs[stage])
            ready.add(stage)
            print("QUALIFIED", stage, len(ready), len(prerequisites), flush=True)
        if adaptive and budget < slots:
            # A low reading during checkout must not serialize the entire run.
            # Keep the existing live guard below even after raising the ceiling:
            # running workers themselves consume part of the initial headroom.
            current, _ = _current_limits(slots)
            if current > budget:
                budget = current
                print("SOURCE_SLOTS", budget, flush=True)
        for stage, required in prerequisites.items():
            if len(workers) - len(ready) >= budget:
                break
            if stage not in workers and ready.issuperset(required):
                # Other programs can consume Windows commit headroom mid-build.
                # Drain active workers under pressure, always allowing one
                # ready stage to make progress when the pool becomes empty.
                if len(workers) > len(ready) and not _parallel_memory_available():
                    if not throttled:
                        print("DEFER additional source workers (memory pressure)", flush=True)
                    throttled = True
                    break
                throttled = False
                start_worker(stage)
        if len(workers) == len(ready) < len(prerequisites):
            raise RuntimeError("incomplete source build dependency graph")
        if len(ready) < len(prerequisites):
            time.sleep(0.2)


def run_stages(job, selected, cache_mib, jobs):
    """Overlap fixed R0/Quest chains and ready Codex work within the job budget.

    Separate processes isolate SQLite writers, GC and input caches. All other
    stages retain their declared order and their independent qualification.
    """
    from genshin_lore.textmap_input_cache import textmap_session

    if type(jobs) is not int or jobs not in (1, 2, 3, 4, 6):
        raise ValueError('build jobs must be 1, 2, 3, 4 or 6')
    workers = {}
    completed = False
    started = time.monotonic()
    outputs = {
        'r0': ('r0',),
        'quest': ('quest_talk', 'quest_narrative', 'native_message',
                  'quest_review', 'quest_review_binding', 'talk_physical'),
        'codex': ('codexquest',),
    }
    def start_worker(stage):
        worker_cache = cache_mib if stage == 'core' else 0
        if worker_cache and getattr(job, "adaptive_jobs", False):
            worker_cache = min(worker_cache, _current_limits(jobs)[1])
        token = str(time.time_ns())
        entry = {'process': None, 'tree': None, 'streams': [], 'command': [],
                 'record': job.output / f'{stage}-worker-{token}.json',
                 'started_seconds': time.monotonic() - started,
                 'observed_finish_seconds': None}
        workers[stage] = entry
        log_paths = [job.output / f'{stage}-worker-{token}.{kind}.log'
                     for kind in ('stdout', 'stderr')]
        entry['paths'] = log_paths
        for path in log_paths:
            entry['streams'].append(path.open('x', encoding='utf-8'))
        command = [sys.executable, str(ROOT / 'scripts/build.py'),
                   '--source', str(job.source), '--source-version', job.version, '--output-root', str(job.output),
                   '--stage', WORKER_GROUPS.get(stage, stage), '--jobs', '1', '--textmap-cache-mib',
                   str(worker_cache)]
        if stage in WORKER_GROUPS:
            command += ['--worker-group', stage]
        if job.history is not None:
            command += ['--historical-source', str(job.history)]
        entry['command'] = command
        env = {**os.environ, 'PYTHONPATH': str(ROOT / 'src'), 'PYTHONUTF8': '1'}
        tree = entry['tree'] = WorkerTree(command, cwd=ROOT, env=env,
                                  stdout=entry['streams'][0], stderr=entry['streams'][1])
        worker = entry['process'] = tree.process
        print('STARTED independent worker', stage, worker.pid, flush=True)
    try:
        adaptive = getattr(job, "adaptive_jobs", False)
        if (jobs >= 3 or adaptive) and tuple(selected) in (STAGES, STAGES[:-1]):
            _parallel_sources(job, workers, start_worker, jobs)
            selected = tuple(stage for stage in selected if stage in ("index", "semantic"))
            if adaptive:
                # Source workers have exited. Size the two full index checks
                # and speculative inference from the memory now available.
                current, _ = _current_limits(jobs)
                job.index_jobs = current
                job.overlap_embeddings = current >= 2 and "semantic" in selected
                print("INDEX_SLOTS", job.index_jobs, flush=True)
        for stage in ('r0', 'quest')[:jobs - 1] if len(selected) > 1 else ():
            if stage in selected:
                start_worker(stage)
        for stage in selected:
            print("STAGE", stage, flush=True)
            for entry in workers.values():
                worker = entry['process']
                code = worker.poll()
                if code is not None and entry['observed_finish_seconds'] is None:
                    entry['observed_finish_seconds'] = time.monotonic() - started
                if code not in (None, 0):
                    raise subprocess.CalledProcessError(worker.returncode, worker.args)
            if stage in workers:
                worker = workers[stage]['process']
                code = worker.wait()
                if workers[stage]['observed_finish_seconds'] is None:
                    workers[stage]['observed_finish_seconds'] = time.monotonic() - started
                if code != 0:
                    raise subprocess.CalledProcessError(code, worker.args)
                # Exit zero is insufficient: independently qualify the actual
                # artifact, exact stage identity and complete verifier receipt.
                job.dependency_inputs(*outputs[stage])
                continue
            with textmap_session(cache_mib if stage == 'core' else 0) as cache:
                getattr(job, stage)()
            if stage == 'core':
                print(json.dumps({'stage': 'textmap_input_cache', **{
                    k: cache[k] for k in ('limit', 'hits', 'misses', 'peak_bytes')}}), flush=True)
            # Core publishes Codex's exact mapping and QuestCodex input. Reuse
            # an idle slot while the parent builds Character/Dialog/small data;
            # never add a fourth concurrent build or infer a dependency graph.
            if (jobs > 1 and 'core' in selected and 'codex' in selected
                    and stage in ('core', 'character', 'narrative', 'simple')
                    and 'codex' not in workers
                    and sum(e['process'].poll() is None for e in workers.values()) < jobs - 1):
                start_worker('codex')
        completed = True
    finally:
        cleanup_errors = []
        pending = getattr(job, "pending_embeddings", None)
        if pending is not None:
            try:
                pending.close()
            except BaseException as exc:
                cleanup_errors.append(exc)
        for entry in workers.values():
            stopped = None  # No returned owner: do not certify startup cleanup.
            try:
                if entry['tree'] is not None:
                    entry['tree'].stop()
                    stopped = True
            except BaseException as exc:
                stopped = False
                cleanup_errors.append(exc)
            entry['stopped'] = stopped
        # Stop every tree before closing/writing any logs. A full disk or one
        # cleanup error must not prevent cancellation of the other worker.
        for entry in workers.values():
            worker = entry['process']
            for stream in entry['streams']:
                stream.close()
            write(entry['record'], {
                'command': entry['command'], 'parent_completed': completed and not cleanup_errors,
                'worker_tree_shutdown_completed': entry['stopped'],
                'worker_returncode': worker.returncode if worker else None,
                'parent_elapsed_seconds': time.monotonic() - started,
                'worker_started_seconds': entry['started_seconds'],
                'worker_observed_finish_seconds': entry['observed_finish_seconds'],
                'stdout': str(entry['paths'][0]), 'stderr': str(entry['paths'][1]),
                'failure_outputs_retained': True,
            })
        if cleanup_errors:
            raise RuntimeError('build worker tree cleanup failed; outputs retained') from cleanup_errors[0]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--source-version", choices=("7.1", "7.2", "7.3"), default="7.1")
    parser.add_argument(
        "--historical-source",
        type=Path,
        help="Pinned historical source for independent field-continuity oracles; not a database",
    )
    parser.add_argument("--output-root", type=Path, required=True)
    parser.add_argument("--stage", choices=(*STAGES, "all"), required=True)
    parser.add_argument("--worker-group", choices=tuple(WORKER_GROUPS), help=argparse.SUPPRESS)
    parser.add_argument('--compact-index',action='store_true',
                        help='Explicit optional VACUUM; default qualifies the original final image without a copy')
    parser.add_argument(
        "--without-semantic",
        action="store_true",
        help="Explicit literal-only full build; not a complete vector build",
    )
    parser.add_argument(
        "--model-cache",
        type=Path,
        help="Existing pinned local model cache; never downloaded implicitly",
    )
    parser.add_argument("--embedding-threads", type=int,
                        help="Positive ONNX build thread count; default Linux <=4 affinity-visible CPUs, other platforms 2")
    parser.add_argument('--textmap-cache-mib', type=int, default=1024,
                        help='Transient lexical input cache per independent reader, 0..1024 MiB; 0 disables')
    parser.add_argument('--jobs', type=int, choices=(1, 2, 3, 4, 6), default=2,
                        help='Full build: 1 serial; 2 overlaps R0; 3/4/6 schedule independent sources and parallel index checks')
    parser.add_argument('--adaptive-jobs', action='store_true',
                        help='Full build: adjust source concurrency up to --jobs and resample before indexing')
    parser.add_argument(
        "--available-allocated-bytes",
        type=int,
        default=None,
        help="Optional budget for additional writes; defaults to output disk free minus reserve, capped by any explicit private storage policy",
    )
    args = parser.parse_args()
    if args.adaptive_jobs and args.stage != "all":
        parser.error("--adaptive-jobs requires --stage all")
    if args.worker_group and (args.jobs != 1 or WORKER_GROUPS[args.worker_group] != args.stage):
        parser.error("a worker group requires its own parent stage and --jobs 1")
    if args.embedding_threads is not None and args.embedding_threads <= 0:
        parser.error("--embedding-threads must be positive")
    if not 0 <= args.textmap_cache_mib <= 1024:
        parser.error('--textmap-cache-mib must be 0..1024')
    if args.stage in ("all", "quest", "events"):
        if args.historical_source is None:
            parser.error(
                "--historical-source required for independent field-continuity verification"
            )
        proof = load(
            ROOT / f"manifests/quest-derived-{args.source_version}/review-field-continuity-v1.json"
        )
        actual = subprocess.check_output(
            ["git", "-C", str(args.historical_source), "rev-parse", "HEAD"], text=True
        ).strip()
        dirty = subprocess.check_output(
            [
                "git",
                "-C",
                str(args.historical_source),
                "status",
                "--porcelain",
                "--untracked-files=all",
            ],
            text=True,
        ).strip()
        if actual != proof["old_source_commit"] or dirty:
            raise ValueError(
                "clean pinned historical source required; no database substitution"
            )
    with_semantic = args.stage == "semantic" or (
        args.stage == "all" and not args.without_semantic
    )
    if args.stage == "semantic" and args.without_semantic:
        parser.error("--stage semantic cannot be combined with --without-semantic")
    if args.stage in ("all", "index", "semantic"):
        peak = FULL_BUILD_PEAK_BYTES if args.stage == "all" else INDEX_BUILD_PEAK_BYTES
        if args.compact_index:
            peak = VACUUM_FULL_PEAK_BYTES if args.stage == 'all' else VACUUM_INDEX_PEAK_BYTES
        if with_semantic:
            peak = (
                peak + 2_000_000_000
                if args.stage == "all"
                else 2_000_000_000
            )
        parent = args.output_root.resolve()
        while not parent.exists():
            parent = parent.parent
        from genshin_lore.storage_policy import available_headroom
        args.available_allocated_bytes = available_headroom(
            ROOT, args.output_root, explicit_budget=args.available_allocated_bytes,
        )
        if (
            args.available_allocated_bytes < peak
            or shutil.disk_usage(parent).free < peak + 1_000_000_000
        ):
            raise ValueError("insufficient freshly measured storage peak headroom (disk free or optional local budget)")
    if with_semantic:
        if args.model_cache is None:
            parser.error(
                "--model-cache required for default full/vector build; use --without-semantic only for an explicit literal-only build"
            )
        if args.adaptive_jobs and sys.platform == 'win32':
            # Set this before importing NumPy. OpenBLAS otherwise reserves
            # per-core scratch space even while only source workers are busy.
            # ONNX inference and HNSW manage their own thread counts.
            os.environ.setdefault('OPENBLAS_NUM_THREADS', '1')
        from scripts.builders.semantic import check_model
        import hnswlib
        import fastembed

        check_model(args.model_cache)
    # Only these stages use an allocation delta. Source workers must not
    # inventory one another's transient files during concurrent publication.
    allocated_start = build_allocation(args.output_root) if args.stage in ("all", "index", "semantic") else 0
    job = Rebuild(args.source, args.output_root, args.historical_source, source_version=args.source_version)
    job.available = args.available_allocated_bytes
    job.allocated_start = allocated_start
    job.with_semantic = with_semantic
    job.adaptive_jobs = args.adaptive_jobs
    job.overlap_embeddings = args.stage == "all" and args.jobs >= 3 and with_semantic
    job.index_jobs = args.jobs if args.jobs >= 3 else 1
    job.model_cache = args.model_cache.resolve() if args.model_cache else None
    job.embedding_threads = args.embedding_threads
    job.compact_index = args.compact_index
    selected = (
        tuple(s for s in STAGES if s != "semantic" or with_semantic)
        if args.stage == "all"
        else (args.worker_group or args.stage,)
    )
    run_stages(job, selected, args.textmap_cache_mib, args.jobs)


def configure_build_git(env):
    """Use one Git for Windows directory cache per invocation, without preload threads.

    Each status still inspects the full worktree and untracked paths. Only
    the build CLI and descendants get these options. Keep any unrelated
    caller-provided command settings and avoid appending again in workers.
    """
    if sys.platform != 'win32':
        return
    options = (('core.preloadindex', 'false'), ('core.fscache', 'true'))
    count = int(env.get('GIT_CONFIG_COUNT', '0'))
    if count < 0 or count > len(env):
        raise ValueError('invalid Git configuration count')
    configured = {env.get(f'GIT_CONFIG_KEY_{i}', '').lower() for i in range(count)}
    if configured.isdisjoint(key for key, _ in options):
        for key, value in options:
            env[f'GIT_CONFIG_KEY_{count}'] = key
            env[f'GIT_CONFIG_VALUE_{count}'] = value
            count += 1
        env['GIT_CONFIG_COUNT'] = str(count)
    env.setdefault('GIT_OPTIONAL_LOCKS', '0')


if __name__ == "__main__":
    configure_build_git(os.environ)
    main()

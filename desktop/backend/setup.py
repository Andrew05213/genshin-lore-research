"""Desktop setup bridge. Reads one JSON request and emits a final GLR_RESULT line."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed
import ctypes
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import tomllib
import uuid

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT), str(ROOT / "src")]
from scripts import setup_project as existing_setup  # noqa: E402 - use this installation's source

SERVER = existing_setup.SERVER


def absolute(value, name):
    if not isinstance(value, str) or not value or not Path(value).is_absolute():
        raise ValueError(f"{name} must be an absolute path")
    return Path(value)


def request(raw):
    if not isinstance(raw, dict):
        raise ValueError("Request must be a JSON object")
    action, mode = raw.get("action"), raw.get("dataMode")
    if action not in ("prepare", "configure", "preview", "export", "download") or mode not in (
        "build",
        "pack",
        "quick",
        "existing",
        "later",
    ):
        raise ValueError("Invalid action or dataMode")
    if action == "download" and mode != "quick":
        raise ValueError("Invalid download mode")
    if type(raw.get("semantic")) is not bool:
        raise ValueError("semantic must be a boolean")
    clients = raw.get("clients")
    if (
        not isinstance(clients, list)
        or any(c not in ("codex", "claude", "generic") for c in clients)
        or len(set(clients)) != len(clients)
    ):
        raise ValueError("Invalid clients")
    return (
        action,
        mode,
        absolute(raw.get("config"), "config"),
        absolute(raw.get("dataDir"), "dataDir"),
        raw["semantic"],
        clients,
        absolute(raw.get("project"), "project"),
    )


def run(args):
    args = [str(x) for x in args]
    if args[0] == sys.executable:
        args[1:1] = ["-X", "utf8"]
    print("+ " + subprocess.list2cmdline(args), flush=True)
    env = os.environ.copy()
    env["PYTHONUTF8"] = "1"
    env["PYTHONPATH"] = str(ROOT / "src")
    env.pop("GENSHIN_CITATION_HANDOFF_DIR", None)
    subprocess.run(args, cwd=ROOT, env=env, stderr=subprocess.STDOUT, check=True)


def verify(config):
    print("GLR_PHASE=核验数据、来源和 MCP 连接", flush=True)
    if not config.is_file():
        raise ValueError(f"Runtime config does not exist: {config}")
    run(
        [
            sys.executable,
            ROOT / "scripts/serve_dialogue.py",
            "--config",
            config,
            "--check",
        ]
    )
    # The protocol smoke saves synthetic-use reading cards from the real corpus.
    # Their destination must not be the user's existing evidence directory.
    with tempfile.TemporaryDirectory(prefix="glr-check-") as cards:
        run(
            [
                sys.executable,
                ROOT / "scripts/check_dialogue.py",
                "--config",
                config,
                "--source-cards",
                cards,
            ]
        )


def available_memory():
    """Available physical bytes, including on Windows embeddable Python."""
    if sys.platform != "win32":
        return None
    class MemoryStatus(ctypes.Structure):
        _fields_ = [("length", ctypes.c_uint32), ("load", ctypes.c_uint32),
                    ("total", ctypes.c_uint64), ("available", ctypes.c_uint64),
                    ("remaining", ctypes.c_uint64 * 5)]
    status = MemoryStatus()
    status.length = ctypes.sizeof(status)
    if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
        return status.available
    return None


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
    elif cpus >= 4 and (gib is None or gib >= 5):
        jobs = 2
    else:
        jobs = 1
    return jobs, max(1, min(cpus // 2, 8)), 1024 if gib is not None and gib >= 6 else 0


def inputs(data, source, history, cache, semantic):
    # Budget new checkouts before starting simultaneous transfers. Existing
    # directories still have to pass checkout's exact pin and clean-tree checks.
    reserve = sum(size for path, size in (
        (source, 5_000_000_000), (history, 10_000_000_000),
        (cache, 300_000_000 if semantic else 0),
    ) if not path.exists())
    if existing_setup.headroom(data) < existing_setup.PEAK + reserve:
        raise ValueError("空间不足。请为来源、模型和构建文件预留足够的可用空间。")
    plan_file = ROOT / existing_setup.HISTORY_PLAN
    plan = json.loads(plan_file.read_bytes()) if plan_file.exists() else existing_setup.history_plan(ROOT)
    print(f"GLR_PHASE=准备 7.2 来源、{len(plan['files'])} 个历史文件" + ("和向量模型" if semantic else ""), flush=True)
    workers = max(1, min((os.cpu_count() or 1) // 2, 4))
    def obtain(path, operation, *args, **kwargs):
        # Keep an interrupted transfer out of the final checkout/cache name.
        # Existing inputs always take the original strict validation path.
        if os.path.lexists(path):
            if path.is_symlink() or not path.is_dir():
                raise ValueError(f"来源或缓存目录异常，原路径已保留。{path}")
            operation(path, *args, **kwargs)
            return
        staging = Path(tempfile.mkdtemp(prefix=".download-", dir=data))
        candidate = staging / path.name
        operation(candidate, *args, **kwargs)
        if os.path.lexists(path):
            raise FileExistsError(f"下载目标已存在。{path}")
        candidate.rename(path)
        staging.rmdir()  # only our empty wrapper, never an interrupted transfer

    def download_model(path):
        run([sys.executable, ROOT / "scripts/maintenance/fetch_semantic_model.py",
             "--cache-root", path])

    with ThreadPoolExecutor(max_workers=3) as pool:
        tasks = {
            pool.submit(obtain, source, existing_setup.checkout, existing_setup.SOURCE,
                        existing_setup.TREE, workers=workers): "7.2 来源",
            pool.submit(obtain, history, existing_setup.checkout, existing_setup.HISTORY,
                        existing_setup.HISTORY_TREE, workers=workers, history=plan): "历史文件",
        }
        if semantic:
            tasks[pool.submit(obtain, cache, download_model)] = "向量模型"
        for n, task in enumerate(as_completed(tasks), 1):
            task.result()
            print(f"GLR_PHASE={tasks[task]}已核验  ·  准备资料 {n} / {len(tasks)}", flush=True)


def prepare(mode, config, data, semantic, *, will_configure=False):
    if mode == "later":
        return config, "Data preparation postponed."
    if mode == "existing":
        verify(config)
        return config, "Existing data and MCP verified."
    if not shutil.which("git"):
        raise ValueError(
            "Git is required to obtain the fixed source. Install Git and retry."
        )
    data.mkdir(parents=True, exist_ok=True)
    source = data / f"AnimeGameData-{existing_setup.SOURCE_VERSION}"
    history = data / "AnimeGameData-history"
    output = data / f"rebuilt-{existing_setup.SOURCE_VERSION}"
    cache = data / "model-cache"
    generated = output / "runtime-config.json"
    if config.resolve() != generated.resolve():
        raise ValueError(f"For build, config must be the generated path: {generated}")
    inputs(data, source, history, cache, semantic)
    jobs, threads, textmap = build_limits(os.cpu_count(), available_memory())
    print(f"GLR_PHASE=构建并核验来源库  ·  {jobs} 路构建", flush=True)
    args = [
        sys.executable,
        ROOT / "scripts/build.py",
        "--source-version",
        existing_setup.SOURCE_VERSION,
        "--source",
        source,
        "--historical-source",
        history,
        "--output-root",
        output,
        "--available-allocated-bytes",
        existing_setup.headroom(data),
        "--stage",
        "all",
        "--jobs",
        str(jobs),
        "--textmap-cache-mib",
        str(textmap),
    ]
    args += ["--model-cache", cache, "--embedding-threads", str(threads)] if semantic else ["--without-semantic"]
    run(args)
    # The MCP branch must verify immediately before writing client settings.
    # Do not spend a second full verification here while awaiting confirmation.
    if will_configure:
        return generated, "Build completed. MCP verification pending."
    verify(generated)
    return generated, "Build and MCP verified."


def server(config):
    return {
        "command": sys.executable,
        "args": [str(ROOT / "scripts/serve_dialogue.py"), "--config", str(config)],
    }


def reject_symlink(path, project):
    current = path
    while current != project:
        if current.is_symlink() or current.is_junction():
            raise ValueError(f"Symlink is not modified: {current}")
        current = current.parent


def drafts(config, clients, project):
    if not project.is_dir():
        raise ValueError(f"Project directory does not exist: {project}")
    entry = server(config)
    changes = []
    descriptions = []
    if "codex" in clients:
        path = project / ".codex/config.toml"
        reject_symlink(path, project)
        old = path.read_bytes() if path.exists() else None
        parsed = tomllib.loads((old or b"").decode("utf-8-sig"))
        expected = dict(
            entry,
            enabled=True,
            required=True,
            startup_timeout_sec=90,
            tool_timeout_sec=60,
        )
        servers = parsed.get("mcp_servers", {})
        if not isinstance(servers, dict):
            raise ValueError(f"Invalid mcp_servers: {path}")
        if SERVER in servers and servers[SERVER] != expected:
            raise ValueError(f"Conflicting MCP entry, preserved: {path}")
        if SERVER not in servers:
            lines = ["", f"[mcp_servers.{SERVER}]"] + [
                f"{k} = {json.dumps(v, ensure_ascii=False)}"
                for k, v in expected.items()
            ]
            new = (old or b"") + ("\n".join(lines) + "\n").encode("utf-8")
            tomllib.loads(new.decode("utf-8-sig"))
            changes.append((path, old, new))
        descriptions.append(
            f"Codex: {path}\n" + json.dumps(expected, ensure_ascii=False, indent=2)
        )
    if "claude" in clients:
        path = project / ".mcp.json"
        reject_symlink(path, project)
        old = path.read_bytes() if path.exists() else None
        parsed = json.loads(old.decode("utf-8-sig")) if old is not None else {}
        if not isinstance(parsed, dict) or not isinstance(
            parsed.get("mcpServers", {}), dict
        ):
            raise ValueError(f"Invalid MCP JSON: {path}")
        servers = parsed.setdefault("mcpServers", {})
        if SERVER in servers and servers[SERVER] != entry:
            raise ValueError(f"Conflicting MCP entry, preserved: {path}")
        if SERVER not in servers:
            servers[SERVER] = entry
            changes.append(
                (
                    path,
                    old,
                    (json.dumps(parsed, ensure_ascii=False, indent=2) + "\n").encode(
                        "utf-8"
                    ),
                )
            )
        descriptions.append(
            f"Claude Code: {path}\n" + json.dumps(entry, ensure_ascii=False, indent=2)
        )
    if "generic" in clients:
        descriptions.append(
            "Generic MCP JSON (copy into your client):\n"
            + json.dumps({"mcpServers": {SERVER: entry}}, ensure_ascii=False, indent=2)
        )
    return changes, descriptions


def apply(changes, project):
    # Validate every target before modifying any; keep byte-exact backups for restoration.
    backups = []
    applied = []
    try:
        for path, old, new in changes:
            reject_symlink(path, project)
            path.parent.mkdir(parents=True, exist_ok=True)
            if (path.read_bytes() if path.exists() else None) != old:
                raise ValueError(f"Config changed during setup: {path}")
            backup = None
            if old is not None:
                backup = path.with_name(
                    path.name + ".before-glr-" + uuid.uuid4().hex + ".bak"
                )
                with backup.open("xb") as f:
                    f.write(old)
                backups.append(str(backup))
            temp = path.with_name(".glr-" + uuid.uuid4().hex + ".tmp")
            with temp.open("xb") as f:
                f.write(new)
            if (path.read_bytes() if path.exists() else None) != old:
                raise ValueError(
                    f"Config changed during setup; draft preserved: {temp}"
                )
            os.replace(temp, path)
            applied.append((path, old, new))
    except Exception:
        for path, old, new in reversed(applied):
            if path.exists() and path.read_bytes() == new:
                if old is None:
                    path.unlink()
                else:
                    path.write_bytes(old)
        raise
    return backups


def execute(raw):
    action, mode, config, data, semantic, clients, project = request(raw)
    if mode == "quick":
        from desktop.backend import quick
        if action not in ("download", "prepare") or config.resolve() != (
                quick.destination(data, semantic) / "runtime-config.json").resolve():
            raise ValueError("快速安装目标路径或操作不匹配。")
        expected = raw.get("accessHash")
        if not isinstance(expected, str) or not quick.HEX.fullmatch(expected):
            raise ValueError("请重新选择下载凭证。")
        path = absolute(raw.get("accessFile"), "accessFile")
        if action == "download":
            quick.install(path, data, semantic, expected=expected, download_only=True)
            return {"config": str(config), "text": "加密资料下载完成。"}
        config = quick.install(path, data, semantic, expected=expected, cached_only=raw.get("cachedOnly") is True)
        if raw.get("willConfigure") is True and clients:
            info = "Download completed. MCP verification pending."
        else:
            verify(config)
            info = "Download and MCP verified."
    elif action == "export" or mode == "pack":
        from desktop.backend import offline
        package = absolute(raw.get("package"), "package")
        if action == "export" and mode == "existing":
            offline.create(config, package)
            info = "个人离线包已导出。"
        elif action == "prepare" and mode == "pack":
            if config.resolve() != (data / "offline-7.2/runtime-config.json").resolve():
                raise ValueError("离线资料目标路径不匹配。")
            config = offline.install(package, data)
            if raw.get("willConfigure") is True and clients:
                info = "Import completed. MCP verification pending."
            else:
                verify(config)
                info = "Import and MCP verified."
        else:
            raise ValueError("Invalid offline action")
    elif action == "prepare":
        config, info = prepare(mode, config, data, semantic,
                               will_configure=raw.get("willConfigure") is True and bool(clients))
    else:
        if action == "configure":
            verify(config)
        changes, descriptions = drafts(config, clients, project)
        info = "\n\n".join(descriptions) or "No clients selected."
        if action == "configure":
            backups = apply(changes, project)
            info += "\n\n" + (
                "Backups: " + ", ".join(backups)
                if backups
                else "No existing configuration needed a backup."
            )
    return {"config": str(config), "text": info}


def main():
    try:
        raw = json.loads(sys.stdin.buffer.readline().decode("utf-8-sig"))
        result = execute(raw)
        print(
            "GLR_RESULT="
            + json.dumps(result, ensure_ascii=False, separators=(",", ":")),
            flush=True,
        )
        return 0
    except (
        ValueError,
        OSError,
        subprocess.CalledProcessError,
        json.JSONDecodeError,
    ) as exc:
        print(f"Setup failed: {exc}", flush=True)
        return 1


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    raise SystemExit(main())

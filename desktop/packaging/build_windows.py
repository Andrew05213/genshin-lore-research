"""Compile the native x64 WPF front end and embed a checked, local-only payload."""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tarfile
import zipfile

ROOT = Path(__file__).resolve().parents[2]
BUILD = ROOT / "build/glr-windows"
SOURCE = ROOT / "desktop/windows"
DIST = ROOT / "dist"
APP = BUILD / "Genshin Lore Research.exe"
SETUP = DIST / "Genshin-Lore-Research-Setup.exe"
SMOKE = BUILD / "smoke.exe"
NODE = ROOT / "build/glr-node"
VERSION = "24.24.0"
NODE_INTEGRITY = "3ZX45wc1m2tT3N/wBIqR2WlsmrdjJXJmjx99iR8PeYEdf0ZnYdSGPXITCanxm9fWG9fGSvi7YePeBhoiM4lqvw=="
LICENSE_HASH = "0d3371e921ea91519c5fb046f169eb2fb3ac3a9cee53d06a7e87604425dc491b"


def runtime_node(fetch):
    NODE.mkdir(parents=True, exist_ok=True)
    tar = NODE / f"node-win-x64-{VERSION}.tgz"
    license_file = NODE / "LICENSE"
    if fetch:
        if not tar.exists():
            subprocess.run(
                ["npm.cmd", "pack", f"node-win-x64@{VERSION}", "--ignore-scripts"],
                cwd=NODE,
                check=True,
            )
        if not license_file.exists():
            subprocess.run(
                [
                    "curl.exe",
                    "-fsSL",
                    f"https://raw.githubusercontent.com/nodejs/node/v{VERSION}/LICENSE",
                    "-o",
                    license_file,
                ],
                check=True,
            )
    if (
        hashlib.sha512(tar.read_bytes()).digest() != base64.b64decode(NODE_INTEGRITY)
        or hashlib.sha256(license_file.read_bytes()).hexdigest() != LICENSE_HASH
    ):
        raise ValueError("Node.js runtime or license mismatch")
    with tarfile.open(tar) as archive:
        (NODE / "node.exe").write_bytes(
            archive.extractfile("package/bin/node.exe").read()
        )


def compile_app(output, *, setup=False, smoke=False, payload=False):
    sdk = subprocess.check_output(["dotnet", "--list-sdks"], text=True).splitlines()[-1]
    compiler = (
        Path(sdk.split("[", 1)[1].rstrip("]"))
        / sdk.split()[0]
        / "Roslyn/bincore/csc.dll"
    )
    framework = Path(os.environ["SystemRoot"]) / "Microsoft.NET/Framework64/v4.0.30319"
    libs = (
        "mscorlib System System.Core System.Xaml System.Windows.Forms System.Security System.Net.Http "
        "Microsoft.CSharp System.Drawing System.Web.Extensions System.Xml System.IO.Compression "
        "WPF/WindowsBase WPF/PresentationCore WPF/PresentationFramework"
    ).split()
    command = [
        "dotnet",
        compiler,
        "/nologo",
        "/nostdlib+",
        "/platform:x64",
        "/optimize+",
        "/deterministic+",
        "/codepage:65001",
        "/target:exe" if smoke else "/target:winexe",
        "/out:" + str(output),
        "/resource:Shell.xaml,Shell.xaml",
        *["/reference:" + str(framework / (lib + ".dll")) for lib in libs],
    ]
    if setup:
        command.append("/define:SETUP")
    if smoke:
        command.append("/define:SMOKE")
    if payload:
        for name in ("payload.zip", "files.sha256"):
            command.append(f"/resource:{BUILD / name},{name}")
    subprocess.run(command + sorted(SOURCE.glob("*.cs")), cwd=SOURCE, check=True)


def payload_files():
    sys.path.insert(0, str(ROOT))
    from scripts import setup_project

    plan = BUILD / Path(setup_project.HISTORY_PLAN).name
    plan.write_text(json.dumps(setup_project.history_plan(ROOT), sort_keys=True, indent=2) + "\n",
                    encoding="ascii")
    yield plan, setup_project.HISTORY_PLAN
    yield APP, APP.name
    # Only tracked engine files. Never glob a user's source tree or their data directory.
    paths = subprocess.check_output(
        [
            "git",
            "ls-files",
            "-z",
            "--",
            "scripts",
            "src",
            "manifests",
            "schemas",
            "migrations",
            "recipes",
            ".agents/skills/genshin-lore-research",
            "LICENSE",
            "NOTICE",
            "pyproject.toml",
            "requirements-build.txt",
            "README.md",
        ],
        cwd=ROOT,
    )
    tracked = paths.decode("utf-8").split("\0")
    # A layout recipe contains only pinned whole-file digests and counts.
    from scripts.maintenance.textmap_layout import PINS, ROW_COUNTS
    for version in ROW_COUNTS:
        layout = f"recipes/textmap-layout-{version}.json"
        check_layout((ROOT / layout).read_bytes(), PINS[version][0])
        if layout not in tracked:
            yield ROOT / layout, layout
    for name in tracked:
        if name:
            yield ROOT / name, name
    yield ROOT / "docs/guides/windows-desktop.md", "docs/guides/windows-desktop.md"
    yield ROOT / "desktop/backend/setup.py", "desktop/backend/setup.py"
    yield ROOT / "desktop/backend/early_search.py", "desktop/backend/early_search.py"
    yield ROOT / "desktop/backend/offline.py", "desktop/backend/offline.py"
    yield ROOT / "desktop/backend/quick.py", "desktop/backend/quick.py"
    yield ROOT / "desktop/backend/transfer.py", "desktop/backend/transfer.py"
    yield ROOT / "desktop/packaging/build_quick.py", "desktop/packaging/build_quick.py"
    yield NODE / "node.exe", "node.exe"
    yield NODE / "LICENSE", "desktop/agent/NODE-LICENSE.txt"
    yield ROOT / "desktop/agent/dist/agent.mjs", "desktop/agent/main.mjs"
    yield (
        ROOT / "desktop/agent/dist/THIRD_PARTY_NOTICES.txt",
        "desktop/agent/THIRD_PARTY_NOTICES.txt",
    )
    runtime = ROOT / "build/glr-runtime/python"
    for path in sorted(runtime.rglob("*")):
        if not path.is_file():
            continue
        rel = path.relative_to(runtime)
        if (
            rel.parts[0] in ("Scripts", "include", "libs", "BUILD")
            or "__pycache__" in rel.parts
            or rel.parts[:3] == ("Lib", "site-packages", "bin")
            # Third-party wheels can contain NumPy test arrays and ONNX demo models.
            or path.suffix.lower()
            in (".pyc", ".pyo", ".npy", ".npz", ".onnx", ".onnx_data")
            or path.name == "direct_url.json"
            or (
                len(rel.parts) >= 3
                and rel.parts[:2] == ("Lib", "site-packages")
                and (rel.parts[2] == "pip" or rel.parts[2].startswith("pip-"))
            )
        ):
            continue
        yield path, "python/" + rel.as_posix()


def check_layout(raw, commit):
    from scripts.maintenance.textmap_layout import PINS, ROW_COUNTS

    expected = {PINS[v][0]: n for v, n in ROW_COUNTS.items()}
    plan = json.loads(raw)
    counts = plan["counts_by_sha256"]
    if (set(plan) != {"contract", "commit", "counts_by_sha256"}
            or plan["contract"] != "decimal-key-single-line-v1" or plan["commit"] != commit
            or not isinstance(counts, dict) or len(counts) != 34
            or not all(re.fullmatch("[0-9a-f]{64}", key) and type(n) is int and n > 0
                       for key, n in counts.items())
            or sum(counts.values()) != expected.get(commit)
            or raw.replace(b"\r\n", b"\n") != (json.dumps(plan, sort_keys=True, indent=2) + "\n").encode()):
        raise ValueError("Invalid public TextMap layout recipe")


def package():
    subprocess.run(
        [ROOT / "build/glr-runtime/python/python.exe", "-I", "-c",
         "from cryptography.hazmat.primitives.ciphers.aead import AESGCM; "
         "import zstandard; assert zstandard.__version__ == '0.25.0'"],
        check=True,
    )
    seals = {}
    with zipfile.ZipFile(
        BUILD / "payload.zip", "w", compression=zipfile.ZIP_DEFLATED, compresslevel=3
    ) as z:
        for path, name in payload_files():
            if (
                path.is_symlink()
                or not path.resolve().is_relative_to(ROOT)
                or name.casefold() in seals
                or any(marker in name.casefold() for marker in (".glrkey", ".glrchunk", ".glrpack"))
                or path.suffix.lower()
                in (
                    ".db",
                    ".sqlite",
                    ".hnsw",
                    ".jsonl",
                    ".env",
                    ".onnx",
                    ".onnx_data",
                    ".npy",
                    ".npz",
                    ".part",
                    ".partial",
                )
                or path.name in ("preferences.json", "runtime-config.json")
            ):
                raise ValueError(f"Unsafe or duplicate package entry: {name}")
            data = path.read_bytes()
            z.writestr(name, data)
            seals[name.casefold()] = (
                hashlib.sha256(data).hexdigest().upper() + "  " + name
            )
    (BUILD / "files.sha256").write_text(
        "\n".join(seals.values()) + "\n", encoding="utf-8"
    )


def stage_release(destination, installer, sha):
    """Stage only the tested Windows installer and its checksum in a fresh folder."""
    data = installer.read_bytes()
    if hashlib.sha256(data).hexdigest() != sha:
        raise ValueError("Installer changed during the smoke test")
    destination.mkdir(parents=True, exist_ok=False)
    target = destination / installer.name
    with target.open("xb") as output:
        output.write(data)
    with target.with_suffix(".exe.sha256").open("x", encoding="ascii") as output:
        output.write(f"{sha}  {target.name}\n")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--ui-only", action="store_true", help="Compile and render sample windows only"
    )
    parser.add_argument(
        "--fetch-node",
        action="store_true",
        help="Explicitly download pinned node and license",
    )
    parser.add_argument(
        "--release-dir", type=Path,
        help="Stage only the EXE and SHA-256 in a new directory after the UI smoke test",
    )
    args = parser.parse_args()
    if args.release_dir is not None:
        if args.ui_only:
            parser.error("--release-dir requires a full build")
        if os.path.lexists(args.release_dir):
            parser.error("--release-dir must not already exist")
    BUILD.mkdir(parents=True, exist_ok=True)
    DIST.mkdir(exist_ok=True)
    compile_app(APP)
    if not args.ui_only:
        runtime_node(args.fetch_node)
        subprocess.run(
            [NODE / "node.exe", "build.mjs"], cwd=ROOT / "desktop/agent", check=True
        )
        package()
        compile_app(SETUP, setup=True, payload=True)
        sha = hashlib.sha256(SETUP.read_bytes()).hexdigest()
        SETUP.with_suffix(".exe.sha256").write_text(
            f"{sha}  {SETUP.name}\n", encoding="ascii"
        )
        print(SETUP, SETUP.stat().st_size, sha)
    compile_app(SMOKE, setup=True, smoke=True, payload=not args.ui_only)
    subprocess.run([SMOKE, "--render", BUILD / "screens"], check=True)
    if args.release_dir is not None:
        stage_release(args.release_dir, SETUP, sha)
        print("Release files:", args.release_dir)


if __name__ == "__main__":
    main()

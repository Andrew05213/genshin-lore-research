#!/usr/bin/env python3
"""Assemble the Windows CPython runtime shipped with the GUI installer.

Run from any directory with the repository's Python 3.12 runtime available:
  python desktop/packaging/build_runtime.py
  python desktop/packaging/build_runtime.py --source-python PATH

Dependencies are installed from the repository's hash-pinned
requirements-tools.lock and desktop compression lock. Use a fresh build directory.
"""

from __future__ import annotations

import argparse
import os
from pathlib import Path
import shutil
import subprocess


ROOT = Path(__file__).resolve().parents[2]
DEFAULT_SOURCE = ROOT / "data/python/cpython-3.12.13-windows-x86_64-none"
DEST = ROOT / "build/glr-runtime/python"
LOCK = ROOT / "requirements-tools.lock"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--source-python",
        type=Path,
        default=DEFAULT_SOURCE,
        help="CPython 3.12 x64 standalone runtime directory",
    )
    args = parser.parse_args()
    source = args.source_python.resolve()
    if os.name != "nt":
        parser.error("this artifact targets Windows x64 and must be built on Windows")
    if (
        not (source / "python.exe").is_file()
        or not (source / "python312.dll").is_file()
    ):
        parser.error(f"not a CPython 3.12 Windows runtime: {source}")
    if not LOCK.is_file():
        parser.error(f"lock file missing: {LOCK}")
    version = subprocess.check_output(
        [
            str(source / "python.exe"),
            "-c",
            "import platform; print(platform.python_version())",
        ],
        text=True,
    ).strip()
    if not version.startswith("3.12."):
        parser.error(f"expected Python 3.12, got {version}")
    machine = (
        subprocess.check_output(
            [
                str(source / "python.exe"),
                "-c",
                "import platform; print(platform.machine())",
            ],
            text=True,
        )
        .strip()
        .upper()
    )
    if machine not in {"AMD64", "X86_64"}:
        parser.error(f"expected Windows x64 Python, got {machine}")

    DEST.mkdir(parents=True, exist_ok=False)
    allowed = {
        "dlls",
        "tcl",
        "license.txt",
        "python.exe",
        "python3.dll",
        "python312.dll",
        "pythonw.exe",
        "vcruntime140_1.dll",
        "vcruntime140.dll",
    }
    for item in source.iterdir():
        if item.name.casefold() not in allowed:
            continue
        target = DEST / item.name
        if item.is_dir():
            shutil.copytree(
                item,
                target,
                dirs_exist_ok=True,
                ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "*.pyo"),
            )
        else:
            shutil.copy2(item, target)
    shutil.copytree(
        source / "Lib",
        DEST / "Lib",
        dirs_exist_ok=True,
        ignore=shutil.ignore_patterns("site-packages", "__pycache__", "*.pyc", "*.pyo"),
    )
    # Only bootstrap pip from the clean standalone runtime.
    source_site = source / "Lib/site-packages"
    for package in [source_site / "pip", *source_site.glob("pip-*.dist-info")]:
        shutil.copytree(
            package,
            DEST / "Lib/site-packages" / package.name,
            dirs_exist_ok=True,
            ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "*.pyo"),
        )

    sites = DEST / "Lib/site-packages"
    sites.mkdir(parents=True, exist_ok=True)
    # The installed layout is <install-root>/python/. Keep every path relative
    # to that directory so moving the install tree does not retain this checkout.
    pth = DEST / "python312._pth"
    if not pth.exists():
        pth = DEST / "python._pth"
    lines = [
        "python312.zip",
        ".",
        "DLLs",
        "Lib",
        "Lib\\site-packages",
        "..",
        "..\\src",
        "import site",
    ]
    pth.write_text("\n".join(lines) + "\n", encoding="ascii")
    env = os.environ.copy()
    env.update(
        {
            "PYTHONNOUSERSITE": "1",
            "PYTHONDONTWRITEBYTECODE": "1",
            "PIP_DISABLE_PIP_VERSION_CHECK": "1",
            "PIP_NO_INPUT": "1",
        }
    )
    subprocess.run(
        [
            str(DEST / "python.exe"),
            "-m",
            "pip",
            "install",
            "--require-hashes",
            "--no-compile",
            "--upgrade",
            "--target",
            str(sites),
            "-r",
            str(LOCK),
            "-r",
            str(ROOT / "desktop/packaging/requirements-quick.lock"),
        ],
        cwd=ROOT,
        env=env,
        check=True,
    )

    subprocess.run(
        [str(DEST / "python.exe"), "-m", "pip", "check"], cwd=ROOT, env=env, check=True
    )
    probe = (
        "import sys,site,platform; "
        "assert platform.python_version().startswith('3.12.'); "
        "assert not site.ENABLE_USER_SITE; "
        "import fastembed,hnswlib,mcp,zstandard; "
        "from cryptography.hazmat.primitives.ciphers.aead import AESGCM; "
        "print(platform.python_version(), sys.executable); "
        "print('deps:', fastembed.__file__, hnswlib.__file__, mcp.__file__); "
        "print('site:', site.getsitepackages())"
    )
    subprocess.run(
        [str(DEST / "python.exe"), "-I", "-c", probe], cwd=ROOT, env=env, check=True
    )
    print(f"Runtime ready: {DEST}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

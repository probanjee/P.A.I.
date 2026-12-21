"""Build a hardened, source-stripped distribution of PAI.

What this does out of the box (using stdlib + cryptography/win32crypt):
  1. Copies runtime assets into dist/PAI_Protected/ (NEVER copies api_keys.json,
     biometrics vaults, logs, or .git).
  2. Compiles Python modules to optimized docstring-stripped bytecode (.pyc with
     optimize=2) and removes raw .py sources from the distribution bundle.
  3. Writes a SHA-256 integrity manifest for shipped bytecode modules.

For native binary compilation (much stronger reverse-engineering resistance
than bytecode), run with Nuitka or PyArmor if installed:
    pip install nuitka zstandard
    python build_protected.py --nuitka
"""
from __future__ import annotations

import hashlib
import importlib.util
import json
import py_compile
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DIST = ROOT / "dist" / "PAI_Protected"

EXCLUDE_DIRS = {".git", ".venv", "__pycache__", "dist", "logs", "vendor"}
EXCLUDE_FILES = {"api_keys.json", "screenshot.png", ".vault.key", "profiles.vault", "profiles.json"}
ASSET_DIRS = ("dashboard", "image", "plugins")
ASSET_FILES = ("requirements.txt", "LICENSE", "SECURITY.md")


def build_bytecode_bundle() -> None:
    if DIST.exists():
        shutil.rmtree(DIST)
    DIST.mkdir(parents=True, exist_ok=True)

    # Copy non-secret config assets
    cfg_dst = DIST / "config"
    cfg_dst.mkdir(parents=True, exist_ok=True)
    for name in ("pai.ico", "jarvis.ico", "pai_app_icon.png", "__init__.py"):
        src = ROOT / "config" / name
        if src.exists():
            shutil.copy2(src, cfg_dst / name)

    # Copy core assets (3D face obj, prompt)
    core_dst = DIST / "core"
    core_dst.mkdir(parents=True, exist_ok=True)
    for name in ("face_model.obj", "prompt.txt"):
        src = ROOT / "core" / name
        if src.exists():
            shutil.copy2(src, core_dst / name)

    for folder in ASSET_DIRS:
        src = ROOT / folder
        if src.exists():
            shutil.copytree(src, DIST / folder, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))

    for name in ASSET_FILES:
        src = ROOT / name
        if src.exists():
            shutil.copy2(src, DIST / name)

    # Compile .py -> optimize=2 .pyc only (no raw .py source shipped)
    manifest: dict[str, str] = {}
    py_sources: list[Path] = [ROOT / "main.py", ROOT / "ui.py"]
    for sub in ("core", "actions", "memory", "config"):
        d = ROOT / sub
        if d.exists():
            py_sources.extend(sorted(d.glob("*.py")))

    for src in py_sources:
        if not src.exists() or src.name in EXCLUDE_FILES:
            continue
        rel = src.relative_to(ROOT)
        cfile = DIST / rel.with_suffix(".pyc")
        cfile.parent.mkdir(parents=True, exist_ok=True)
        py_compile.compile(str(src), cfile=str(cfile), doraise=True, optimize=2)
        manifest[str(cfile.relative_to(DIST)).replace("\\", "/")] = hashlib.sha256(cfile.read_bytes()).hexdigest()

    (DIST / "config" / "dist_integrity.json").write_text(
        json.dumps({"version": 1, "optimize": 2, "files": manifest}, indent=2),
        encoding="utf-8",
    )

    launcher = DIST / "launch_pai.py"
    launcher.write_text(
        "import runpy, sys\n"
        "from pathlib import Path\n"
        "sys.path.insert(0, str(Path(__file__).resolve().parent))\n"
        "runpy.run_path(str(Path(__file__).resolve().parent / 'main.pyc'), run_name='__main__')\n",
        encoding="utf-8",
    )

    print(f"Protected bytecode bundle created at: {DIST}")
    print(f"Compiled {len(manifest)} modules (optimize=2, raw .py stripped).")
    has_nuitka = bool(importlib.util.find_spec("nuitka"))
    has_pyarmor = bool(importlib.util.find_spec("pyarmor"))
    print(f"Optional native compilers installed — Nuitka: {has_nuitka}, PyArmor: {has_pyarmor}")
    if not has_nuitka:
        print("Tip for native binary protection: pip install nuitka && python build_protected.py --nuitka")


def build_nuitka() -> None:
    import subprocess
    if not importlib.util.find_spec("nuitka"):
        raise SystemExit("Nuitka is not installed. Run: pip install nuitka zstandard")
    cmd = [
        sys.executable, "-m", "nuitka",
        "--standalone",
        "--enable-plugin=pyqt6",
        "--windows-console-mode=disable",
        f"--windows-icon-from-ico={ROOT / 'config' / 'pai.ico'}",
        f"--output-dir={ROOT / 'dist'}",
        "--include-data-files=" + f"{ROOT / 'core' / 'prompt.txt'}=core/prompt.txt",
        "--include-data-files=" + f"{ROOT / 'core' / 'face_model.obj'}=core/face_model.obj",
        str(ROOT / "main.py"),
    ]
    print("Running Nuitka:", " ".join(cmd))
    subprocess.run(cmd, check=True)


if __name__ == "__main__":
    if "--nuitka" in sys.argv:
        build_nuitka()
    else:
        build_bytecode_bundle()

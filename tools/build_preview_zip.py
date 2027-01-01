"""Build and verify OpenMCU-Lab-preview.zip reproducibly (stdlib only).

Usage (from project root):
    python tools/build_preview_zip.py
    python tools/build_preview_zip.py --output path/to.zip --no-verify
"""

import argparse
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import zipfile

ROOT = Path(__file__).resolve().parent.parent
PLAN_NAME = "嵌入式验证平台产品计划.md"
ROOT_FILES = [
    "lab.py", "README.md", "AGENT.md", "AGENTS.md", "LICENSE",
    ".gitignore", ".gitattributes", "OpenMCU-Lab.cmd",
    "requirements-mcp.txt", "requirements-uart.txt",
]
SHIP_DIRS = ("openmcu", "firmware", "platform", "scenarios", "tests", "demo", "examples", "tools")
FORBIDDEN = [b"Administrator", b"D:\\A", b"D:/A/", b"VSCode/extensions",
             b"VSCode\\extensions", b"AppData\\", b"Users\\ADMINI"]


def collect_files():
    files = [ROOT / name for name in ROOT_FILES]
    for folder in SHIP_DIRS:
        files.extend(p for p in (ROOT / folder).rglob("*")
                     if p.is_file() and "__pycache__" not in p.parts
                     and p.suffix != ".pyc" and not p.name.endswith(".lock"))
    return sorted(set(p.resolve() for p in files))


def check_links(base):
    base = Path(base).resolve()
    for doc in base.rglob("*.md"):
        text = doc.read_text(encoding="utf-8")
        for target in re.findall(r"\]\(([^)]+)\)", text):
            target = target.strip().strip("<>").split("#", 1)[0]
            if not target or target.startswith(("https:", "http:", "mailto:")):
                continue
            resolved = (doc.parent / target).resolve()
            if not resolved.exists() or not resolved.is_relative_to(base):
                raise AssertionError(f"Broken relative link in {doc.relative_to(base)}: {target}")


def run_checked(cwd, args, env):
    proc = subprocess.run([sys.executable, "-X", "utf8", *args], cwd=cwd, env=env,
                          capture_output=True, text=True, timeout=300)
    if proc.returncode != 0:
        raise AssertionError(f"Command failed ({proc.returncode}): {' '.join(args)}\n"
                             f"{proc.stdout[-600:]}\n{proc.stderr[-600:]}")


def build(output, verify=True):
    plan = ROOT.parent / PLAN_NAME
    if not plan.is_file():
        raise FileNotFoundError(f"Missing local product plan: {plan}")
    files = collect_files()
    scanner = Path(__file__).resolve()
    for path in files:
        if path == scanner:
            continue  # The privacy marker list itself lives in this file.
        data = path.read_bytes()
        for marker in FORBIDDEN:
            if marker in data:
                raise AssertionError(f"Sensitive machine string {marker!r} in {path}")

    output = Path(output).resolve()
    with tempfile.TemporaryDirectory(prefix="openmcu-preview-") as tmp:
        tmp_path = Path(tmp)
        archive = tmp_path / "preview.zip"
        with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED, compresslevel=8) as z:
            for path in files:
                z.write(path, "OpenMCU-Lab/" + path.relative_to(ROOT).as_posix())
            z.write(plan, PLAN_NAME)
        with zipfile.ZipFile(archive) as z:
            if z.testzip() is not None:
                raise AssertionError("Zip CRC check failed")
            z.extractall(tmp_path / "unpack")
        unpack = tmp_path / "unpack"
        check_links(unpack)
        if verify:
            sys.path.insert(0, str(ROOT))
            from openmcu.build import find_gcc, find_renode
            folder = unpack / "OpenMCU-Lab"
            env = dict(os.environ, HTTP_PROXY="http://127.0.0.1:1",
                       HTTPS_PROXY="http://127.0.0.1:1", NO_PROXY="localhost,127.0.0.1",
                       RENODE=str(find_renode()), ARM_GCC=str(find_gcc()))
            run_checked(folder, ["-m", "unittest", "discover", "-s", "tests"], env)
            for result in sorted((folder / "demo").glob("*/result.json")):
                rel = result.parent.relative_to(folder).as_posix()
                run_checked(folder, ["lab.py", "check", rel], env)
        shutil.copyfile(archive, output)
    print(f"Built {output} · {len(files) + 1} files · {output.stat().st_size} bytes · verified={verify}")


if __name__ == "__main__":
    options = argparse.ArgumentParser(description=__doc__)
    options.add_argument("--output", default=str(ROOT.parent / "OpenMCU-Lab-preview.zip"))
    options.add_argument("--no-verify", action="store_true", help="Skip extracted unittest and demo checks")
    args = options.parse_args()
    build(args.output, verify=not args.no_verify)

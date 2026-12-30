"""Copy a verified run into demo/<name> for distribution. Run from the project directory.

    python tools/export_demo.py runs/<batch> demo/<name>

Build logs, monitor configuration and history stay out of the package. The two
local path prefixes Renode prints are replaced with [local] and the affected
evidence digests are updated. The copy is rejudged from raw evidence before use.
"""

import hashlib
import json
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from openmcu.build import find_renode  # noqa: E402
from openmcu.experiment import check_run  # noqa: E402

SKIP = ("build.log", "config.ini", "history", "*.tmp")
TEXT = (".log", ".resc", ".repl", ".json", ".jsonl", ".uart", ".c", ".h", ".diff", ".cs", ".ld", ".ini")


def export(source, target):
    source, target = (Path(p).resolve() for p in (source, target))
    if target.exists():
        raise SystemExit(f"{target} already exists. Remove it explicitly to replace a demo.")
    check_run(source)
    prefixes = (str(Path(find_renode()).resolve().parent / "scripts"), str(source))
    shutil.copytree(source, target, ignore=shutil.ignore_patterns(*SKIP))
    for log in target.glob("*/r*/renode.log"):
        text = original = log.read_text(encoding="utf-8")
        for prefix in prefixes:
            text = text.replace(prefix, "[local]")
        if text != original:
            log.write_text(text, encoding="utf-8", newline="")
            evidence = log.parent / "evidence.json"
            data = json.loads(evidence.read_text(encoding="utf-8"))
            data["files"]["renode.log"] = hashlib.sha256(log.read_bytes()).hexdigest()
            evidence.write_text(json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False) + "\n",
                                encoding="utf-8")
    for path in target.rglob("*"):
        if path.is_file() and path.suffix in TEXT and any(p.encode() in path.read_bytes() for p in prefixes):
            raise SystemExit(f"Local path left in {path}")
    index = check_run(target)
    print(f"Exported {len(index['entries'])} runs to {target} · batch exit {index['exit']}")


if __name__ == "__main__":
    if len(sys.argv) != 3:
        raise SystemExit(__doc__)
    export(*sys.argv[1:])

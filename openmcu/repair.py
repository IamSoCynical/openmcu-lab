"""Verify narrowly matched source edits on a disposable copy and fresh stimuli."""

import difflib
import re
import shutil
from pathlib import Path

from .build import RUNTIME, SOURCES, compile_elf, find_gcc, sha
from .devices import SHT45, device
from .diagnosis import diagnose
from .experiment import (check_run, copy_snapshot, load_json, project_tree, run_batch,
                         save_json)
from .project import compile_project, local_path, read_project
from .retest import comparison_counts, source_variant
from .scenarios import ROOT, Step, read_steps


_REWRITES = {
    "byte_order": (
        r"\((?P<frame>[a-zA-Z_]\w*)\[1\]\s*<<\s*8\)\s*\|\s*(?P=frame)\[0\]",
        r"(\g<frame>[0] << 8) | \g<frame>[1]"),
    "q10": (r"(?P<value>\b[a-zA-Z_]\w*\.humidity)\s*/\s*10[uU]?\b",
            r"(\g<value> * 100u + 512u) / 1024u"),
    "overflow_rh": (r"(\b[a-zA-Z_]\w*\s*\*\s*)10000[uU]?\b", r"\g<1>10000ull"),
    "overflow_temp": (r"(\b[a-zA-Z_]\w*\s*\*\s*)20000[uU]?\b", r"\g<1>20000ull"),
}


def propose(detail):
    """Require a single candidate location and multiple independently failing inputs."""
    if detail["verdict"] != "FAIL" or len(detail["hypotheses"]) != 1:
        return None
    cause = detail["hypotheses"][0]
    key = cause["hypothesis"]
    if key not in _REWRITES or len(cause["matches"]) < 2:
        return None
    if (len({item["expected"] for item in cause["matches"]}) < 2
            or detail.get("location_count", len(detail["locations"])) != len(detail["locations"])):
        return None
    if {m["step"] for m in cause["matches"]} != set(detail["failed_steps"]):
        return None
    pattern, replacement = _REWRITES[key]
    changes = []
    for location in detail["locations"]:
        line = location["text"]
        if (key not in location["causes"] or len(line) >= 200
                or any(c in line for c in ('"', "'", "#", "/*", "//"))):
            continue
        edited, count = re.subn(pattern, replacement, line)
        if count == 1:
            changes.append({"hypothesis": key, "file": location["file"], "line": location["line"],
                            "old": line, "new": edited})
    return changes[0] if len(changes) == 1 else None


def holdout_steps(steps):
    """Use a deterministic disjoint set, including threshold and negative values."""
    used = {(s.temp, s.rh) for s in steps}
    points = [(-21.11, 40.94), (0.25, 40.97), (29.67, 87.62), (42.37, 2.19),
              (21.71, 72.88), (78.3, 93.02), (-3.81, 19.13), (55.55, 55.55)]
    # At most 64 existing inputs can coincide with this sequence.
    points.extend(((n * 97 % 10700 - 2500) / 100, (n * 733 % 10001) / 100) for n in range(80))
    fresh = []
    for point in points:
        if point not in used:
            fresh.append(Step(f"额外验证 {len(fresh) + 1:02}", *point))
            used.add(point)
        if len(fresh) == 8:
            break
    return fresh


def prepare_candidate(original, target, manifest, edit):
    """Patch one verified input file and reconstruct its build from the captured manifest."""
    copy_snapshot(original, target, manifest)
    tree = project_tree(manifest)
    root = (target / tree).resolve()
    path = root / local_path(root, edit["file"])
    lines = path.read_bytes().decode("utf-8").splitlines(True)
    line = edit["line"] - 1
    if not 0 <= line < len(lines) or lines[line].strip() != edit["old"]:
        raise ValueError("The candidate source line changed after diagnosis")
    changed = lines.copy()
    changed[line] = changed[line].replace(edit["old"], edit["new"], 1)
    path.write_bytes("".join(changed).encode("utf-8"))
    diff = difflib.unified_diff(lines, changed, fromfile=f"a/{tree}/{edit['file']}",
                                tofile=f"b/{tree}/{edit['file']}")
    (target.parent / "change.diff").write_bytes("".join(diff).encode("utf-8"))
    snapshot = {**manifest, "files": dict(manifest["files"])}
    if edit["file"] == "openmcu_adapter.c" and "adapter_sha256" in manifest:
        snapshot["adapter_sha256"] = sha(path)
    else:
        snapshot["files"][edit["file"]] = sha(path)
    return snapshot


def compile_candidate(build, manifest, sensor, address):
    gcc = find_gcc()
    if project_tree(manifest) == "src":
        if sensor != SHT45 or set(manifest["files"]) != set(SOURCES):
            raise ValueError("Missing complete decoder source snapshot")
        compile_elf(build, gcc, ["src/" + f for f in SOURCES if f.endswith(".c")])
        return
    runtime = build / "src"
    runtime.mkdir()
    for name in RUNTIME:
        shutil.copyfile(ROOT / "firmware" / name, runtime / name)
    source = build / "project"
    names = list(manifest["sources"])
    if manifest.get("adapter_sha256"):
        names.append("openmcu_adapter.c")
    config = {"sensor": sensor.key, "transport": manifest["transport"], "sources": names,
              "defines": manifest["defines"], "include_dirs": manifest["include_dirs"]}
    save_json(source / "openmcu.json", config)
    project = read_project(source)
    compile_project(build, gcc, project, address)


def repair_result(folder, original, holdout):
    """Recompute the acceptance gate. Both comparisons exercise the same ELF pair."""
    for key in ("images", "board_sha256", "model_sha256", "renode", "address", "sensor"):
        if original[key] != holdout[key]:
            raise ValueError(f"{key} differs between baseline and additional verification")
    if set(original["images"]) != {"before", "after"} or not original.get("retest_of"):
        raise ValueError("Repair comparison is missing its baseline")
    if holdout_steps(read_steps(folder / "scenario.json")) != read_steps(folder / "holdout/scenario.json"):
        raise ValueError("Additional verification inputs changed")
    first = comparison_counts(folder, original)
    second = comparison_counts(folder / "holdout", holdout)
    blocked = original["exit"] == 2 or holdout["exit"] == 2
    fixed = (original["exit"] == holdout["exit"] == 0 and bool(first["fixed"])
             and not first["regressed"] and not second["regressed"])
    return {"verdict": "BLOCKED" if blocked else "PASS" if fixed else "FAIL",
            "exit": 2 if blocked else 0 if fixed else 1, "changes": first,
            "holdout_changes": second, "holdout_steps": holdout["steps"],
            "holdout_result": sha(folder / "holdout/result.json"),
            "original_result": sha(folder / "result.json")}


def check_repair(folder, index):
    if load_json(folder / "holdout/result.json").get("mode") != "test":
        raise ValueError("Invalid additional experiment")
    holdout = check_run(folder / "holdout")
    expected = repair_result(folder, index, holdout)
    if load_json(folder / "repair.json") != expected:
        raise ValueError("Repair summary does not match the two comparisons")
    return expected


def try_repair(folder, source, variant=None, notify=None):
    source = Path(source)
    index = check_run(source)
    original = source_variant(index, variant)
    diagnostic = diagnose(source, original, index=index)
    edit = propose(diagnostic)
    if not edit:
        raise ValueError("缺少唯一匹配的源码或失败样本，请先用 diagnose 核对证据。")
    sensor = device(index.get("sensor", "sht45"))
    address = sensor.address(index.get("address"))
    steps = sensor.steps(source / "scenario.json")
    extra = holdout_steps(steps)
    old = source / original
    build = folder / "candidate"
    manifest = index["projects"][original]
    updated = prepare_candidate(old, build, manifest, edit)
    compile_candidate(build, updated, sensor, address)
    for name in ("Sensirion-LICENSE.txt", "Driver-LICENSE.txt"):
        if (old / name).is_file():
            shutil.copyfile(old / name, build / name)
    images = {"before": old / "firmware.elf", "after": build / "firmware.elf"}
    origin = {
        "run": index["run"], "variant": original, "baseline_sha256": index["images"][original],
        "scenario_sha256": index["scenario_sha256"], "board_sha256": index["board_sha256"],
        "model_sha256": index.get("model_sha256"), "renode": index["renode"],
        "candidate_sha256": sha(images["after"]), "diff_sha256": sha(folder / "change.diff"),
        "hypothesis": edit["hypothesis"], "additional_check": True,
    }
    main = run_batch(folder, steps, list(images), jobs=2, images=images, sensor=sensor,
                     address=address, notify=notify, retest_of=origin,
                     snapshots={"before": manifest, "after": updated}, completing_repair=True)
    holdout = folder / "holdout"
    holdout.mkdir()
    additional = run_batch(holdout, extra, list(images), jobs=2, images=images, sensor=sensor,
                           address=address, notify=notify)
    result = repair_result(folder, main, additional)
    save_json(folder / "repair.json", result)
    check_run(folder)
    return main, result

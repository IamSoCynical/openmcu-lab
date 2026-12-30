"""Rebuild one candidate against an existing, verified set of failed and passing inputs."""

import difflib
from pathlib import Path

from .build import build_cube, build_example, find_gcc, firmware_choices, sha
from .devices import SHT45, device
from .experiment import check_run, decoder_snapshot, load_json, run_batch
from .project import build_project, read_project
from .scenarios import read_steps


def source_variant(index, requested=None):
    if index["mode"] == "swap":
        raise ValueError("Select the candidate subfolder for a single-driver retest")
    if requested is None and len(index["images"]) == 1:
        return next(iter(index["images"]))
    if requested not in index["images"]:
        raise ValueError("Choose a single baseline: " + ", ".join(index["images"]))
    return requested


def comparison_counts(folder, index):
    changes = {"fixed": [], "regressed": [], "still_failing": [], "blocked": [], "unblocked": []}
    for n in range(1, index["rounds"] + 1):
        batches = [load_json(folder / v / f"r{n:02}" / "evidence.json")["rows"]
                   for v in ("before", "after")]
        for old, new in zip(*batches, strict=True):
            pair = old["verdict"], new["verdict"]
            if pair[1] == "BLOCKED":
                category = "blocked"
            elif pair[0] == "BLOCKED":
                category = "unblocked"
            elif pair == ("FAIL", "PASS"):
                category = "fixed"
            elif pair == ("PASS", "FAIL"):
                category = "regressed"
            elif pair == ("FAIL", "FAIL"):
                category = "still_failing"
            else:
                continue
            changes[category].append({"round": n, "step": old["index"], "name": old["name"],
                                      "before": old["code"], "after": new["code"]})
    return changes


def save_diff(old, new, target):
    """Only show the differences between previously captured project inputs."""
    for part in ("project", "src"):
        if not (old / part).is_dir() or not (new / part).is_dir():
            continue
        files = sorted({p.relative_to(base) for base in (old, new) for p in (base / part).rglob("*")
                        if p.is_file() and p.suffix in (".c", ".h", ".inc")})
        with target.open("w", encoding="utf-8") as out:
            for name in files:
                lines = []
                for base in (old, new):
                    path = base / name
                    if not path.resolve().is_relative_to(base.resolve()):
                        raise ValueError("Project source outside the experiment")
                    lines.append(path.read_text(encoding="utf-8", errors="replace").splitlines(True)
                                 if path.is_file() else [])
                out.writelines(difflib.unified_diff(*lines, fromfile="a/" + name.as_posix(),
                                                    tofile="b/" + name.as_posix()))
        if target.stat().st_size:
            return


def retest(folder, source, *, baseline=None, project=None, elf=None, driver=None, variant=None, notify=None):
    source = Path(source)
    index = check_run(source)
    original = source_variant(index, baseline)
    if index.get("signals") and elf is None:
        raise ValueError("An SRAM baseline requires an updated ELF with the same observation variables")
    sensor = device(index.get("sensor", "sht45"))
    address = sensor.address(index.get("address"))
    steps = read_steps(source / "scenario.json")
    if sum(value is not None for value in (project, elf, driver, variant)) != 1:
        raise ValueError("Select exactly one replacement project, variant or ELF")
    if driver and sensor != SHT45:
        raise ValueError("The decoder is for SHT45 only")
    if project and project.sensor != sensor:
        raise ValueError("Retest requires the same sensor as the baseline")
    if variant and variant not in firmware_choices(sensor):
        raise ValueError("Candidate firmware is not available for this sensor")
    old_dir = source / original
    before = old_dir / "firmware.elf"
    snapshots = {}
    if original in index.get("projects", {}):
        snapshots["before"] = index["projects"][original]
    if elf is None:
        build = folder / "candidate"
        gcc = find_gcc()
        if project or sensor != SHT45:
            snapshots["after"] = build_project(build, gcc, project or read_project(sensor.example), address,
                                                 variant=variant or "project")
        elif variant in ("cube", "sensirion"):
            build_cube(build, gcc, vendor=variant == "sensirion")
        else:
            build_example(build, gcc, variant or "driver", source=driver)
            snapshots["after"] = decoder_snapshot(build)
        elf = build / "firmware.elf"
        save_diff(old_dir, build, folder / "change.diff")
    origin = {
        "run": index["run"], "variant": original, "baseline_sha256": index["images"][original],
        "scenario_sha256": index["scenario_sha256"], "board_sha256": index["board_sha256"],
        "model_sha256": index.get("model_sha256"), "renode": index["renode"],
        "candidate_sha256": sha(elf),
    }
    if (folder / "change.diff").is_file():
        origin["diff_sha256"] = sha(folder / "change.diff")
    return run_batch(folder, steps, ["before", "after"], jobs=2,
                     images={"before": before, "after": elf}, sensor=sensor, address=address,
                     notify=notify, retest_of=origin, snapshots=snapshots, signals=index.get("signals"))

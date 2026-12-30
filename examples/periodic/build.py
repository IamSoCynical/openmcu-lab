"""Rebuild the bare-metal periodic example from the unpacked project."""

import argparse
import json
import sys
import shutil
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))

from openmcu.build import RUNTIME, SOURCES, compile_elf, copy_example, find_gcc
from openmcu.devices import AHT20, SENSORS, SHT45, device
from openmcu.experiment import create_run
from openmcu.project import compile_project, read_project
from openmcu.scenarios import ROOT


def build(sensor, output, swapped=False):
    dest = create_run(output, "periodic-" + sensor.key)
    gcc = find_gcc()
    if sensor == SHT45:
        copy_example(dest / "src", "swapped" if swapped else "good")
    else:
        if swapped:
            raise ValueError("The byte-order example is for SHT45")
        (dest / "src").mkdir()
        for name in RUNTIME:
            shutil.copyfile(ROOT / "firmware" / name, dest / "src" / name)
    shutil.copyfile(HERE / "main.c", dest / "src/main.c")
    mapping = json.loads((HERE / "signals.json").read_text(encoding="utf-8"))
    if sensor == AHT20:
        mapping.update(boot_ms=120, period_ms=130)
    flags = ["-DEXTERNAL_MILLISECOND_TICK", f"-DSAMPLE_PERIOD_MS={mapping['period_ms']}"]
    if sensor == SHT45:
        compile_elf(dest, gcc, ["src/"+s for s in SOURCES if s.endswith(".c")], flags)
    else:
        project = read_project(sensor.example)
        for name in project.files():
            path = dest / "project" / name
            path.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(project.root / name, path)
        if project.license:
            shutil.copyfile(project.root / project.license, dest / "Driver-LICENSE.txt")
        compile_project(dest, gcc, project, sensor.address(), extra_flags=flags)
    (dest / "signals.json").write_text(json.dumps(mapping,indent=2)+"\n", encoding="utf-8")
    return dest


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sensor", choices=SENSORS, default="sht45")
    parser.add_argument("--swapped", action="store_true")
    parser.add_argument("--output", type=Path, default=ROOT / "runs")
    args = parser.parse_args()
    directory = build(device(args.sensor), args.output, args.swapped)
    print(directory)

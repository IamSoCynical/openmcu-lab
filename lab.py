"""OpenMCU Lab. Run from this directory with Python 3.10+."""

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path

from openmcu.bench import compare_bus
from openmcu.build import CONTROLS, WIRING_CONTROLS, find_gcc, find_renode, firmware_choices, version
from openmcu.devices import SENSORS, device
from openmcu.experiment import LABELS, check_run, create_run, load_json, run_batch, save_json
from openmcu.profiles import F4_WIRING_VARIANTS, profile as mcu_profile_by_key
from openmcu.project import read_project
from openmcu.scenarios import ROOT, read_steps
from openmcu.swap import SWAP_SCENARIO, conditions, run_swap, select_sensors


def select_device(parser):
    parser.add_argument("--sensor", choices=SENSORS, help="Defaults to the selected project or sht45")
    parser.add_argument("--address", type=lambda s: int(s, 0), help="Sensor address, e.g. 0x77")


def clock_option(parser):
    parser.add_argument("--clock", type=int, choices=(8, 72), default=8, metavar="{8,72}",
                        help="CPU clock: 8 MHz HSI (default) or 8 MHz HSE with PLL x9 = 72 MHz, PCLK1 36 MHz")


def bus_options(parser):
    parser.add_argument("--occupied", action="append", default=[], metavar="NAME=0x44")
    parser.add_argument("--vdd", type=float, help="Supply voltage at the bare sensor")
    parser.add_argument("--period-ms", type=float, help="Desired period including bus time")


def parser():
    cli = argparse.ArgumentParser(description="OpenMCU Lab · STM32F103C8 / SHT45 / AHT20 / BME280")
    sub = cli.add_subparsers(dest="action", required=True)
    doctor = sub.add_parser("doctor", help="Check local tools and print setup guidance")
    doctor.add_argument("--json", action="store_true", help="Print machine-readable tool status")
    agent = sub.add_parser("mcp", help="Serve the local lab over stdio (optional MCP SDK)")
    agent.add_argument("--elf", type=Path, help="Allow the agent to exercise this prebuilt image")
    agent.add_argument("--signals", type=Path, help="Observe an external periodic ELF through SRAM")
    agent.add_argument("--project", type=Path, help="Expose one local driver project to MCP")
    select_device(agent)
    wiring = sub.add_parser("preflight", help="Check direct I2C1 device selection")
    select_device(wiring)
    bus_options(wiring)
    wiring.add_argument("--wait-ms", type=float, help="Delay between command and read")
    wiring.add_argument("--all", action="store_true", help="Compare candidate-specific default delays")
    inspect = sub.add_parser("inspect", help="Read driver inputs and the test plan without building")
    inspect.add_argument("project", type=Path, nargs="?")
    select_device(inspect)
    clock_option(inspect)
    explain = sub.add_parser("diagnose", help="Recompute candidate failure mechanisms from evidence")
    explain.add_argument("folder", type=Path)
    explain.add_argument("--variant", help="Firmware name or candidate sensor for a comparison")
    explain.add_argument("--round", type=int, default=1)
    repair = sub.add_parser("repair", help="Try a supported fix on a copy and verify extra inputs")
    repair.add_argument("folder", type=Path)
    repair.add_argument("--variant", choices=LABELS)
    repair.add_argument("--output", type=Path, default=ROOT / "runs")
    repair.add_argument("--json", action="store_true")
    retest = sub.add_parser("retest", help="Retest a new driver against a verified baseline")
    retest.add_argument("folder", type=Path)
    retest.add_argument("--baseline", choices=LABELS, help="Select an image in a multi-image batch")
    replacement = retest.add_mutually_exclusive_group(required=True)
    replacement.add_argument("--project", type=Path)
    replacement.add_argument("--elf", type=Path)
    replacement.add_argument("--driver", type=Path, help="SHT45 decoder C file")
    replacement.add_argument("--variant", choices=LABELS)
    retest.add_argument("--output", type=Path, default=ROOT / "runs")
    retest.add_argument("--json", action="store_true")
    bench = sub.add_parser("uart", help="Cross-check raw frames and reported values")
    bench.add_argument("--sensor", choices=SENSORS, default="sht45")
    bench.add_argument("--trim", help="33-byte BME280 calibration in hex (0x88 block, then 0xE1)")
    source = bench.add_mutually_exclusive_group(required=True)
    source.add_argument("--log", type=Path, help="Existing text capture, one response per line")
    source.add_argument("--port", help="Explicit serial device, 115200 baud. Sends R for each sample.")
    bench.add_argument("--samples", type=int, default=3, help="Number of requests for a live port")
    bench.add_argument("--save-scenario", action="store_true", help="Save exact data frames for reuse")
    studio = sub.add_parser("studio", help="Edit sensor inputs and replay captured firmware locally")
    studio.add_argument("folder", type=Path, nargs="?")
    studio.add_argument("--project", type=Path, help="Connect a project directory for rebuilds")
    studio.add_argument("--port", type=int, default=0)
    studio.add_argument("--open", action="store_true", help="Open the loopback URL in a browser")
    check = sub.add_parser("check", help="Recompute verdicts from an existing evidence folder")
    check.add_argument("folder", type=Path)
    report = sub.add_parser("report", help="Rebuild the interactive report from verified evidence")
    report.add_argument("folder", type=Path)
    for action, help_text in (("run", "Evaluate one firmware"), ("qualify", "Test known controls"),
                              ("swap", "Compare sensors under shared conditions"),
                              ("compare", "Run two ELF files under exactly the same scenario"),
                              ("replay", "Replay saved firmware without rebuilding")):
        p = sub.add_parser(action, help=help_text)
        p.add_argument("--rounds", type=int, default=1)
        p.add_argument("--jobs", type=int, default=min(6, os.cpu_count() or 1))
        p.add_argument("--output", type=Path, default=ROOT / "runs")
        p.add_argument("--json", action="store_true", help="Machine-readable result on stdout")
        if action in ("run", "qualify", "compare"):
            select_device(p)
            clock_option(p)
        if action in ("run", "compare"):
            p.add_argument("--signals", type=Path, help="Observe named SRAM variables in a periodic ELF")
        if action != "qualify":
            p.add_argument("--scenario", type=Path, help="Override the saved or device-specific scenario")
        if action in ("run", "qualify"):
            p.add_argument("--mcu", choices=("stm32f103", "stm32f407"), default=None,
                           help="Board MCU profile: stm32f103 (default) or opt-in stm32f407 (16 MHz HSI)")
        if action == "run":
            group = p.add_mutually_exclusive_group()
            group.add_argument("--variant", choices=sorted({v for s in SENSORS.values()
                                                           for v in firmware_choices(s)}), default="good")
            group.add_argument("--elf", type=Path, help="Prebuilt ELF implementing the lab UART contract")
            group.add_argument("--driver", type=Path, help="Replacement for firmware/sht45.c")
            group.add_argument("--project", type=Path, help="Local openmcu.json or its directory")
        elif action == "swap":
            bus_options(p)
            p.add_argument("--sensor", action="append", choices=SENSORS, help="Repeat to select candidates")
            p.add_argument("--bme-address", type=lambda s: int(s, 0), help="BME280 address (0x76 or 0x77)")
            p.add_argument("--project", action="append", type=Path, default=[],
                           help="Use a local project for its sensor, once per candidate")
            p.add_argument("--image", action="append", default=[], metavar="SENSOR=PATH",
                           help="Use an already-built ARM ELF for one candidate")
            p.add_argument("--signals", action="append", default=[], metavar="SENSOR=PATH",
                           help="Use SRAM variables for this candidate's prebuilt image")
        elif action == "compare":
            p.add_argument("before", type=Path)
            p.add_argument("after", type=Path)
        elif action == "replay":
            p.add_argument("folder", type=Path)
            p.add_argument("--mcu", choices=("stm32f103", "stm32f407"), default=None,
                           help="Must match the replayed batch's MCU profile; inherited when omitted")
            p.add_argument("--variant", choices=LABELS, action="append", help="Repeat to compare two images")
        else:
            p.add_argument("--cube", action="store_true", help="Also test a local STM32CubeF1 HAL build")
            p.add_argument("--wiring", action="store_true", help="Test clock gating, pins and I2C timing setup")
            p.add_argument("--sensirion", action="store_true", help="Test the SHT4x vendor driver on Cube HAL")
    return cli


def progress(event):
    prefix = event.get("sensor", "")
    if event["event"] == "start":
        print(f"{prefix} PID {event['pid']} | {event['total']} runs".lstrip(), flush=True)
    elif event["event"] == "finish":
        print(f"{prefix} {event['variant']:9} {event['round']:02d} {event['verdict']:7} "
              f"{event['counts']} · {event['process']['seconds']} s", flush=True)


def run_replacement(args, replay=None):
    images = {}
    signals = {}
    if replay:
        previous = check_run(replay)
        if args.variant:
            raise ValueError("Swap replay uses the original candidate firmware")
        sensors = select_sensors(previous["candidates"])
        config = previous["conditions"]
        projects = {}
        scenario = args.scenario or replay / "scenario.json"
    else:
        sensors = select_sensors(args.sensor)
        addresses = {} if args.bme_address is None else {"bme280": args.bme_address}
        config = conditions(sensors, args.occupied, args.vdd, args.period_ms, addresses)
        projects = {}
        for path in args.project:
            project = read_project(path)
            if project.sensor.key in projects:
                raise ValueError("Select one driver per sensor")
            projects[project.sensor.key] = project
        for item in args.image:
            name, sep, path = item.partition("=")
            if not sep or not path or name in images:
                raise ValueError("Use one --image SENSOR=firmware.elf per candidate")
            images[device(name).key] = Path(path)
        if args.signals:
            from openmcu.signals import read_signals
            for item in args.signals:
                name, sep, path = item.partition("=")
                if not sep or not path or name in signals:
                    raise ValueError("Use one --signals SENSOR=signals.json per candidate")
                signals[device(name).key] = read_signals(path)
        scenario = args.scenario or SWAP_SCENARIO
    steps = read_steps(scenario)
    folder = create_run(args.output, "swap")
    if not args.json:
        print(folder, flush=True)
    index = run_swap(folder, steps, sensors, config, projects=projects, images=images, signals=signals, replay=replay,
                     rounds=args.rounds, jobs=args.jobs, notify=None if args.json else progress)
    return publish(args, folder, index)


def main(args):
    if args.action == "swap":
        return run_replacement(args)
    if args.action == "diagnose":
        from openmcu.diagnosis import diagnose
        result = diagnose(args.folder, args.variant, args.round)
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return {"PASS": 0, "FAIL": 1, "BLOCKED": 2}[result["verdict"]]
    if args.action == "repair":
        from openmcu.repair import try_repair
        folder = create_run(args.output, "repair")
        if not args.json:
            print(folder, flush=True)
        index, _ = try_repair(folder, args.folder, args.variant, None if args.json else progress)
        return publish(args, folder, index)
    if args.action == "inspect" and args.project:
        from openmcu.project import inspect_project
        print(json.dumps(inspect_project(args.project, args.sensor, args.address, args.clock), ensure_ascii=False, indent=2))
        return 0
    signals = None
    if getattr(args, "signals", None):
        from openmcu.signals import read_signals
        if args.action != "compare" and not args.elf:
            raise ValueError("--signals requires --elf")
        signals = read_signals(args.signals)
    project = read_project(args.project) if getattr(args, "project", None) and args.action != "studio" else None
    name = getattr(args, "sensor", None) or (project.sensor.key if project else "sht45")
    sensor = device(name)
    address = sensor.address(getattr(args, "address", None))
    if project and project.sensor != sensor:
        raise ValueError("The chosen sensor does not match openmcu.json")
    if args.action == "retest":
        from openmcu.retest import retest
        folder = create_run(args.output, "retest")
        if not args.json:
            print(folder, flush=True)
        index = retest(folder, args.folder, baseline=args.baseline, project=project,
                       elf=args.elf, driver=args.driver, variant=args.variant, notify=None if args.json else progress)
        return publish(args, folder, index)
    if args.action == "inspect":
        from openmcu.project import test_plan
        print(json.dumps(test_plan(sensor, address, project, args.clock), ensure_ascii=False, indent=2))
        return 0
    if args.action == "mcp":
        from openmcu.agent import start
        start(args.elf, sensor=sensor, address=address, project=project, signals=signals)
        return 0
    if args.action == "preflight":
        from openmcu.bench import check_bus
        if args.all:
            if args.sensor or args.wait_ms is not None or args.address is not None:
                raise ValueError("Use --all with shared bus conditions only")
            result = compare_bus(select_sensors(), args.occupied, args.vdd, args.period_ms)
            print(json.dumps(result, ensure_ascii=False))
            return int(all(v["verdict"] == "FAIL" for v in result.values()))
        outcome = check_bus(args.occupied, args.vdd, args.period_ms, args.wait_ms,
                            sensor=sensor, address=address)
        print(json.dumps(outcome, ensure_ascii=False))
        return int(outcome["verdict"] == "FAIL")
    if args.action == "uart":
        from openmcu.bench import acquire, recorded_steps, review, review_log
        capture = None
        if args.log:
            data = review_log(args.log, sensor, args.trim)
        else:
            data = review(acquire(args.port, args.samples), "serial", sensor, args.trim)
            if len(data["rows"]) != args.samples:
                data["verdict"] = "BLOCKED"
            data["requested"] = args.samples
            capture = create_run(ROOT / "runs" / "bench", "serial")
            data["folder"] = str(capture)
            save_json(capture / "capture.json", data)
        if args.save_scenario:
            steps = recorded_steps(data)
            if capture is None:
                capture = create_run(ROOT / "runs" / "bench", "file")
                save_json(capture / "capture.json", data)
            save_json(capture / "scenario.json", [s.record() for s in steps])
            data["scenario"] = str(capture / "scenario.json")
        print(json.dumps(data, ensure_ascii=False))
        return {"PASS": 0, "FAIL": 1, "BLOCKED": 2}[data["verdict"]]
    if args.action == "studio":
        from openmcu.studio import serve
        if not 0 <= args.port <= 65535:
            raise ValueError("Invalid port")
        serve(args.folder, args.port, args.open, args.project)
        return 0
    if args.action == "doctor":
        from openmcu.doctor import collect, format_text
        report = collect()
        if args.json:
            print(json.dumps(report, ensure_ascii=False, indent=2))
        else:
            print(format_text(report))
        return report["exit"]
    if args.action in ("check", "report"):
        index = check_run(args.folder)
        print(f"Verified {len(index['entries'])} runs from raw evidence. Batch exit {index['exit']}.")
        if args.action == "report":
            from openmcu.report import render
            print(render(args.folder, index))
        return 0

    replay = None
    images = None
    scenario = getattr(args, "scenario", None)
    elf, driver = getattr(args, "elf", None), getattr(args, "driver", None)
    if args.action == "qualify":
        variants = list(CONTROLS[sensor.key])
        if args.cube:
            variants.append("cube")
        mcu_name = args.mcu or "stm32f103"
        if mcu_name != "stm32f103" and (args.cube or args.sensirion):
            raise ValueError("MCU profile qualification does not support --cube or --sensirion")
        if args.wiring:
            variants.extend(F4_WIRING_VARIANTS if mcu_name != "stm32f103" else WIRING_CONTROLS)
        if args.sensirion:
            variants.append("sensirion")
        prefix = "controls"
    elif args.action == "compare":
        scenario = args.scenario
        images = {"before": args.before, "after": args.after}
        variants = list(images)
        prefix = "compare"
    elif args.action == "replay":
        replay = args.folder
        previous = load_json(replay / "result.json")
        if previous.get("mode") == "swap":
            return run_replacement(args, replay)
        prev_mcu = previous.get("mcu_profile", "stm32f103")
        if args.mcu and args.mcu != prev_mcu:
            raise ValueError(f"Replay batch uses {prev_mcu}; --mcu {args.mcu} is not compatible with it")
        sensor = device(previous.get("sensor", "sht45"))
        scenario = args.scenario or replay / "scenario.json"
        variants = args.variant or list(previous["images"])
        prefix = "replay"
    else:
        scenario = args.scenario
        prefix = args.variant
        if elf:
            prefix = "external"
            images = {"external": elf}
            if args.mcu and args.mcu != "stm32f103":
                print(f"提示：外部预编译 ELF 将按 {args.mcu} 板级 profile（固定 16 MHz HSI）仿真；"
                      "请确认固件的晶振/外设初始化与该 profile 一致。", file=sys.stderr)
            else:
                print(f"提示：外部预编译 ELF 将按 --clock {args.clock} MHz 仿真；请确认其晶振/PLL 编译配置一致，"
                      "否则可能判为时钟配置不符或启动/初始化受阻。", file=sys.stderr)
        if driver:
            prefix = "driver"
        if project:
            prefix = "project"
        variants = [prefix]
    mcu_name = (args.mcu or (prev_mcu if replay else "stm32f103")) if args.action in ("run", "replay", "qualify") else "stm32f103"
    mcu_prof = None if mcu_name == "stm32f103" else mcu_profile_by_key(mcu_name)
    steps = sensor.steps(scenario)
    folder = create_run(args.output, prefix)
    if not args.json:
        print(folder, flush=True)
    index = run_batch(folder, steps, variants, args.rounds, args.jobs, qualify=args.action == "qualify",
                      images=images, driver=driver, replay=replay, notify=None if args.json else progress,
                      sensor=sensor, address=address, project=project, signals=signals,
                      clock_mhz=getattr(args, "clock", 8), mcu_profile=mcu_prof)
    return publish(args, folder, index)


def publish(args, folder, index):
    from openmcu.report import render
    output = render(folder, index)
    repair = None
    if args.action == "repair":
        repair = load_json(folder / "repair.json")
        render(folder / "holdout", check_run(folder / "holdout"))
    if args.json:
        result = {"folder": str(folder), **index}
        if repair:
            result.update(exit=repair["exit"], repair=repair)
        if set(index["images"]) == {"before", "after"}:
            from openmcu.retest import comparison_counts
            result["changes"] = comparison_counts(folder, index)
        if len(index["images"]) == 1:
            result["first_run"] = load_json(folder / next(iter(index["images"])) / "r01" / "evidence.json")
        print(json.dumps(result, ensure_ascii=False))
    else:
        print(f"Verified {len(index['entries'])} runs in {index['seconds']} s · {output}")
        if args.action == "qualify":
            print("Control matrix:", "MATCH" if index["exit"] == 0 else "MISMATCH")
        if repair:
            print(f"Repair {repair['verdict']} · fixed {len(repair['changes']['fixed'])} · "
                  f"{repair['holdout_steps']} additional inputs · {folder / 'change.diff'}")
        if index["mode"] == "swap":
            for name, result in index["outcomes"].items():
                print(f"{name}: {result} ({index['preflight'][name]['address']})")
    return repair["exit"] if repair else index["exit"]


if __name__ == "__main__":
    for stream in (sys.stderr, sys.stdout):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    options = parser().parse_args()
    try:
        sys.exit(main(options))
    except (OSError, ValueError, RuntimeError, KeyError, TypeError, subprocess.SubprocessError) as error:
        if getattr(options, "json", False) or options.action in ("preflight", "uart", "inspect", "diagnose"):
            print(json.dumps({"exit": 2, "verdict": "BLOCKED", "error": str(error)}, ensure_ascii=False))
        else:
            print(f"BLOCKED · {error}", file=sys.stderr)
        sys.exit(2)

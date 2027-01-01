"""Produce isolated runs and recheckable evidence for one or more ARM images."""

import concurrent.futures
import hashlib
import json
import os
import shutil
import tempfile
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

from .build import (CONTROLS, SOURCES, WIRING_CONTROLS, build_cube, build_example, check_elf, find_gcc,
                    find_renode, firmware_choices, sha, version)
from .devices import AHT20, HS3001, RCC_MODEL, SHT45, board_bytes, device
from .emulator import profile_board_bytes, script, simulate
from .judge import BLOCKED, FAIL, inspect_run
from .profiles import F4_WIRING_VARIANTS, profile as mcu_profile_by_key, variants_for
from .project import build_project, local_path, read_project
from .scenarios import ROOT, read_steps
from .signals import parse_signals, resolve_signals

LABELS = {
    "good": "参考固件",
    "swapped": "字节序颠倒",
    "stuck": "固定读数",
    "skip_crc": "跳过校验",
    "early": "过早读取",
    "silent": "无串口输出",
    "cube": "Cube HAL",
    "sensirion": "Sensirion 原厂",
    "external": "导入固件",
    "driver": "自选驱动",
    "before": "修改前",
    "after": "修改后",
    "project": "独立驱动工程",
    "ignore_busy": "忽略忙状态",
    "ignore_status": "忽略状态位",
    "overflow": "32 位乘法溢出",
    "scale": "湿度量纲错误",
    "push_pull": "引脚误设推挽",
    "no_clock": "漏开外设时钟",
    "divider": "时钟分频错误",
    "rise": "上升时间配置错误",
    "clock_values": "外设时钟参数不匹配",
}
# Qualification checks test the laboratory itself, independently of firmware verdicts.
BASE = ["MEASURED"] * 12
BASE[3] = BASE[5] = "CRC_REJECTED"
BASE[7] = "BUS_REPORTED"


def expected_codes(variant, sensor=SHT45, mcu_profile=None):
    # Expected codes describe sensor/driver semantics (plus the board wiring code map).
    # Both F103 and F4 profiles run the same step-level expectations for shared variants.
    if variant in WIRING_CONTROLS:
        issue = {"push_pull": "PIN_MODE", "no_clock": "CLOCK_GATE",
                 "divider": "I2C_CCR", "rise": "I2C_TRISE", "clock_values": "I2C_FREQUENCY"}[variant]
        return [issue] * len(sensor.steps())
    if sensor != SHT45:
        return peripheral_codes(variant, sensor)
    if variant == "silent":
        return ["BOOT"] * len(BASE)
    codes = BASE.copy()
    if variant == "skip_crc":
        codes[3] = codes[5] = "BAD_CRC_ACCEPTED"
    elif variant in ("swapped", "stuck", "early"):
        replacement = {"swapped": "BYTE_ORDER", "stuck": "TEMPERATURE", "early": "EARLY_READ"}
        for n, code in enumerate(codes):
            if code == "MEASURED" and (n > 0 or variant == "early"):
                codes[n] = replacement[variant]
    return codes


def peripheral_codes(variant, sensor):
    # Freeze the expected outcomes separately from the simulator and the verdict code.
    if sensor == HS3001:
        # Steps 8/10 are bus faults, step 12 replays a stale-status frame.
        count = 12
        if variant == "silent":
            return ["BOOT"] * count
        faults = {8: "BUS_REPORTED", 10: "BUS_REPORTED", 12: "STALE_REJECTED"}
        result = []
        for i in range(1, count + 1):
            code = faults.get(i, "MEASURED")
            if variant == "early" and code != "BUS_REPORTED":
                code = "EARLY_READ"
            elif variant == "stuck" and code == "MEASURED" and i != 1:
                code = "TEMPERATURE"
            elif variant == "swapped" and code == "MEASURED":
                code = "BYTE_ORDER"
            elif variant == "ignore_status" and code == "STALE_REJECTED":
                code = "BAD_STALE_ACCEPTED"
            result.append(code)
        return result
    if sensor == AHT20:
        faults = {4: "CRC_REJECTED", 6: "BUSY_REJECTED", 8: "BUS_REPORTED", 10: "BUS_REPORTED"}
        count = 14
        humidity_errors = {1, 2, 3, 5, 9, 13, 14}
    else:
        faults = {5: "BUS_REPORTED", 7: "BUS_REPORTED"}
        count = 11
        humidity_errors = {1, 2, 3, 4, 6, 8, 9, 10, 11}
    if variant == "silent":
        return ["BOOT"] * count
    result = []
    for i in range(1, count + 1):
        code = faults.get(i, "MEASURED")
        if variant == "early" and code != "BUS_REPORTED":
            code = "EARLY_READ"
        elif variant == "stuck" and code == "MEASURED" and i != 1:
            code = "TEMPERATURE"
        elif variant == "skip_crc" and code == "CRC_REJECTED":
            code = "BAD_CRC_ACCEPTED"
        elif variant == "ignore_busy" and code == "BUSY_REJECTED":
            code = "WRONG_STATUS"
        elif variant in ("overflow", "scale") and i in humidity_errors:
            code = "HUMIDITY"
        result.append(code)
    return result


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def save_json(path, data):
    text = json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(text + "\n", encoding="utf-8")
    tmp.replace(path)


def load_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def evidence_files(directory):
    return sorted(p for p in directory.iterdir() if p.is_file() and
                  p.suffix in (".elf", ".repl", ".resc", ".log", ".uart", ".cs"))


def evaluate(directory, steps, process, variant, qualify, sensor=SHT45, address=None, signals=None,
             audit=False, clock_mhz=8, mcu_profile=None):
    record = inspect_run(directory, steps, process, sensor, address, signals, audit, clock_mhz,
                         mcu_profile=mcu_profile)
    record.update(variant=variant, label=LABELS[variant], process=process,
                  files={f.name: sha(f) for f in evidence_files(directory)})
    if qualify:
        match = [r["code"] for r in record["rows"]] == expected_codes(variant, sensor, mcu_profile=mcu_profile)
        boot_ok = record["boot"] == "READY"
        if variant == "silent":
            boot_ok = (not record["boot"] and all(not row["uart"] for row in record["rows"])
                       and all(row.get("tx") and len(row["rx"]) == (
                           0 if row["fault"] in ("absent", "busy") else sensor.frame_bytes)
                               for row in record["rows"])
                       and len(list(directory.glob("*.uart"))) == 1 + len(steps)
                       and process["exit"] == 0 and not process["timeout"])
        record["matched"] = match and boot_ok
    return record


def check_run(directory, *, completing_repair=False):
    """Rejudge from raw observations. A missing, extra or altered evidence file is an error."""
    directory = Path(directory)
    index = load_json(directory / "result.json")
    if index.get("mode") == "swap":
        from .swap import check_swap
        return check_swap(directory, index)
    sensor = device(index.get("sensor", "sht45"))
    clock_mhz = index.get("clock_mhz", 8)
    if type(clock_mhz) is not int or clock_mhz not in (8,72):
        raise ValueError("Unsupported experiment clock")
    address = sensor.address(index.get("address"))
    mcu_prof = mcu_profile_by_key(index["mcu_profile"]) if index.get("mcu_profile") else None
    signals = index.get("signals")
    if signals is not None:
        parse_signals(signals)
        if index["mode"] != "test":
            raise ValueError("SRAM observation is only supported for firmware tests")
    steps = read_steps(directory / "scenario.json")
    sensor.validate(steps)
    if sha(directory / "scenario.json") != index["scenario_sha256"]:
        raise ValueError("Scenario changed")
    if index["mode"] == "qualify" and steps != sensor.steps():
        raise ValueError("Qualification requires the original bundled scenario")
    if index["mode"] == "qualify" and not set(index["images"]).issuperset(CONTROLS[sensor.key]):
        raise ValueError("Qualification controls are missing")
    required_wiring = WIRING_CONTROLS if mcu_prof is None else F4_WIRING_VARIANTS
    if index.get("wiring_controls") and not set(index["images"]).issuperset(required_wiring):
        raise ValueError("Board configuration controls are missing")
    if (index["steps"] != len(steps) or index["mode"] not in ("qualify", "test")
            or type(index["rounds"]) is not int or not 1 <= index["rounds"] <= 100):
        raise ValueError("Invalid run metadata")
    if "experiment_sha256" in index and index["experiment_sha256"] != sha(directory / "experiment.resc"):
        raise ValueError("Original experiment script changed")
    batch = load_json(directory / "batch.json")
    if any(index.get(key) != value for key, value in batch.items() if key != "entries"):
        raise ValueError("Original batch metadata and final results differ")
    if "retest_of" in index:
        check_baseline(directory, index)
    if not set(index.get("projects", {})).issubset(index["images"]):
        raise ValueError("Source metadata without a corresponding firmware")
    for label, digest in index["images"].items():
        if label not in LABELS or sha(directory / label / "firmware.elf") != digest:
            raise ValueError("Firmware mismatch")
        if label in index.get("projects", {}):
            manifest = index["projects"][label]
            source = (directory / label / project_tree(manifest)).resolve()
            if source.parent != (directory / label).resolve():
                raise ValueError("Source directory outside the experiment")
            if manifest["sensor"] != sensor.key or not manifest["files"]:
                raise ValueError("Project sensor or sources missing")
            for name, checksum in manifest["files"].items():
                if sha(source / local_path(source, name)) != checksum:
                    raise ValueError(f"{label}: project input changed: {name}")
            if "adapter_sha256" in manifest and sha(source / "openmcu_adapter.c") != manifest["adapter_sha256"]:
                raise ValueError(f"{label}: driver adapter changed")
    seen = set()
    for entry in index["entries"]:
        variant = entry["variant"]
        n = entry["round"]
        if (variant not in index["images"] or type(n) is not int or not 1 <= n <= index["rounds"]
                or (variant, n) in seen):
            raise ValueError("Invalid run index")
        seen.add((variant, n))
        path = directory / variant / f"r{n:02}"
        if path.resolve().parent.parent != directory.resolve():
            raise ValueError("Invalid experiment directory")
        proc = entry["process"]
        result = evaluate(path, steps, proc, variant, index["mode"] == "qualify", sensor, address, signals,
                          audit=index.get("audit", False), clock_mhz=clock_mhz, mcu_profile=mcu_prof)
        if result != load_json(path / "evidence.json"):
            raise ValueError(f"{path.name}/{variant}: stored observations differ from raw evidence")
        if summarize(result, n) != entry:
            raise ValueError(f"{path.name}/{variant}: incorrect summary")
        if (result["files"]["firmware.elf"] != index["images"][variant]
                or result["files"]["lab.repl"] != index["board_sha256"]):
            raise ValueError("Firmware or board changed")
        if "experiment_sha256" in index and result["files"]["lab.resc"] != index["experiment_sha256"]:
            raise ValueError("Inconsistent stimulation script across runs")
        if sensor.model and result["files"].get(sensor.model.name) != index["model_sha256"]:
            raise ValueError("Peripheral model changed")
        if clock_mhz == 72 and result["files"].get(RCC_MODEL.name) != index["rcc_sha256"]:
            raise ValueError("Clock model changed")
    expected = {(v, n) for v in index["images"] for n in range(1, index["rounds"] + 1)}
    if seen != expected or not seen or index["exit"] != exit_code(index["entries"]):
        raise ValueError("Batch incomplete or inconsistent")
    if index.get("retest_of", {}).get("additional_check") and not completing_repair:
        from .repair import check_repair
        check_repair(directory, index)
    return index


def check_baseline(directory, index):
    source = index["retest_of"]
    for key in ("board_sha256", "scenario_sha256", "model_sha256", "renode"):
        if source[key] != index.get(key):
            raise ValueError(f"{key} changed since the baseline. Run a fresh comparison.")
    if index["images"] != {"before": source["baseline_sha256"], "after": source["candidate_sha256"]}:
        raise ValueError("The retest images differ from the selected inputs")
    if "diff_sha256" in source and sha(directory / "change.diff") != source["diff_sha256"]:
        raise ValueError("Source diff changed")


def project_tree(manifest):
    return "src" if manifest.get("interface") == "sht45-decoder" else "project"


def decoder_snapshot(directory):
    source = directory / "src"
    return {"sensor": "sht45", "transport": "register", "interface": "sht45-decoder",
            "sources": ["sht45.c"], "defines": {}, "include_dirs": [],
            "files": {name: sha(source / name) for name in SOURCES}}


def copy_snapshot(original, target, manifest):
    """Keep only files whose hashes are bound to the previously checked firmware."""
    tree = project_tree(manifest)
    source = (original / tree).resolve()
    files = dict(manifest["files"])
    if "adapter_sha256" in manifest:
        files["openmcu_adapter.c"] = manifest["adapter_sha256"]
    for name, digest in files.items():
        relative = local_path(source, name)
        dest = target / tree / relative
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source / relative, dest)
        if sha(dest) != digest:
            raise ValueError(f"{name} changed while copying the source snapshot")


def summarize(result, n):
    item = {key: result[key] for key in ("variant", "verdict", "counts", "codes", "process")}
    if "matched" in result:
        item["matched"] = result["matched"]
    return dict(item, round=n)


def exit_code(entries):
    if all("matched" in item for item in entries):
        return 0 if all(item["matched"] for item in entries) else 1
    if any(item["verdict"] == BLOCKED for item in entries):
        return 2
    if {item["variant"] for item in entries} == {"before", "after"}:
        entries = [item for item in entries if item["variant"] == "after"]
    return 1 if any(item["verdict"] == FAIL for item in entries) else 0


def create_run(parent, prefix):
    parent = Path(parent).resolve()
    parent.mkdir(parents=True, exist_ok=True)
    date = datetime.now().strftime("%Y%m%d-%H%M%S")
    return Path(tempfile.mkdtemp(prefix=f"{date}-{prefix}-", dir=parent))


def run_batch(folder, steps, variants, rounds=1, jobs=1, *, qualify=False,
              images=None, driver=None, notify=None, replay=None, sensor=None, address=None,
              project=None, retest_of=None, snapshots=None, completing_repair=False, signals=None,
              clock_mhz=8, mcu_profile=None):
    if isinstance(mcu_profile, str):
        mcu_profile = mcu_profile_by_key(mcu_profile)
    if mcu_profile is not None:
        if clock_mhz != 8:
            raise ValueError("MCU profile clock is fixed at 16 MHz HSI; --clock 72 applies to stm32f103 only")
        if project or driver or signals or retest_of or snapshots:
            raise ValueError("MCU profiles currently support built-in SHT45 builds, --elf and replay only")
    if not 1 <= rounds <= 100 or not 1 <= jobs <= 12:
        raise ValueError("Use 1–100 rounds and 1–12 parallel workers")
    if not variants or any(v not in LABELS for v in variants) or len(set(variants)) != len(variants):
        raise ValueError("Choose distinct supported firmware versions")
    if snapshots and (not images or not set(snapshots).issubset(images)):
        raise ValueError("Source snapshots must match the imported images")
    if (driver and variants != ["driver"]) or ("driver" in variants and not (driver or replay)):
        raise ValueError("The driver selection must match the requested firmware")
    if project:
        if variants != ["project"] or replay or images or (sensor and sensor != project.sensor):
            raise ValueError("Select the project sensor and one project firmware")
        sensor = project.sensor
    if replay:
        previous = check_run(replay)
        if previous["mode"] == "swap":
            raise ValueError("Use a swap replay for a multiple-sensor experiment")
        sensor = device(previous.get("sensor", "sht45"))
        signals = previous.get("signals")
        clock_mhz = previous.get("clock_mhz", 8)
        prev_mcu = previous.get("mcu_profile")
        if mcu_profile is not None and mcu_profile["key"] != prev_mcu:
            raise ValueError("Selected --mcu differs from the replayed batch MCU profile")
        if mcu_profile is None and prev_mcu:
            mcu_profile = mcu_profile_by_key(prev_mcu)
        address = sensor.address(previous.get("address"))
        if not set(variants).issubset(previous["images"]) or qualify or driver or images:
            raise ValueError("Select firmware from the current experiment to replay")
    sensor = sensor or SHT45
    address = sensor.address(address)
    sensor.validate(steps)
    if mcu_profile is not None:
        if sensor.key not in mcu_profile["sensor_keys"]:
            raise ValueError(f"MCU profile {mcu_profile['key']} does not support sensor {sensor.key}")
        allowed = variants_for(mcu_profile, sensor.key)
        if not (images or replay) and not set(variants).issubset(allowed):
            raise ValueError(f"Variants {list(variants)} unsupported by {mcu_profile['key']}/{sensor.key}; "
                             f"choose from {', '.join(allowed)}")
    board_digest = (hashlib.sha256(board_bytes(sensor, address, clock_mhz)).hexdigest()
                    if mcu_profile is None
                    else hashlib.sha256(profile_board_bytes(sensor, address, mcu_profile)).hexdigest())
    model_digest = sha(sensor.model) if sensor.model else None
    if replay and (previous["board_sha256"] != board_digest or previous.get("model_sha256") != model_digest):
        raise ValueError("The board or sensor model has changed since this experiment")
    if replay and clock_mhz == 72 and previous["rcc_sha256"] != sha(RCC_MODEL):
        raise ValueError("The clock model has changed since this experiment")
    if driver and sensor != SHT45:
        raise ValueError("--driver is an SHT45 decoder. Use --project for a driver with I2C access.")
    if not (images or replay or project or driver) and not set(variants).issubset(firmware_choices(sensor)):
        raise ValueError(f"Supported {sensor.part} variants: {', '.join(firmware_choices(sensor))}")
    if qualify and (steps != sensor.steps() or not set(variants).issuperset(CONTROLS[sensor.key])):
        raise ValueError("Qualification requires the original scenario and all control builds")
    if images:
        if set(variants) != set(images) or qualify or driver:
            raise ValueError("Provide one prebuilt ELF per selected variant")
        for path in images.values():
            check_elf(path, mcu_profile=mcu_profile)
    if signals is not None:
        if not (images or replay) or qualify:
            raise ValueError("SRAM observation requires a prebuilt ELF")
        parse_signals(signals)
    started = time.monotonic()
    renode = find_renode()
    gcc = None if images or replay else find_gcc()
    save_json(folder / "scenario.json", [s.record() for s in steps])
    (folder / "experiment.resc").write_text(script(steps, sensor, address, signals, clock_mhz, mcu_profile=mcu_profile),
                                            encoding="ascii")
    info = {
        "run": folder.name, "created_utc": now(),
        "mode": "qualify" if qualify else "test",
        "renode": version(renode), "compiler": version(gcc) if gcc else "Imported ELF",
        "scenario_sha256": sha(folder / "scenario.json"),
        "experiment_sha256": sha(folder / "experiment.resc"),
        "sensor": sensor.key, "address": address, "projects": {}, "audit": True,
        "board_sha256": board_digest, "model_sha256": model_digest,
        "steps": len(steps), "rounds": rounds, "jobs": min(jobs, rounds * len(variants)),
        "images": {}, "entries": []
    }
    if mcu_profile is not None:
        info["mcu_profile"] = mcu_profile["key"]
    if clock_mhz == 72:
        info.update(clock_mhz=clock_mhz, rcc_sha256=sha(RCC_MODEL))
    if signals:
        info["signals"] = signals
    wiring_required = WIRING_CONTROLS if mcu_profile is None else F4_WIRING_VARIANTS
    if qualify and set(variants).issuperset(wiring_required):
        info["wiring_controls"] = True
    if replay:
        info["compiler"] = previous["compiler"]
        info["replay_of"] = previous["run"]
        if previous["renode"] != info["renode"]:
            raise ValueError("Renode version differs from the original experiment")
    lock = threading.Lock()

    def log(**event):
        with lock:
            with (folder / "progress.jsonl").open("a", encoding="utf-8") as writer:
                writer.write(json.dumps({"time": now(), **event}, ensure_ascii=False) + "\n")
            if notify:
                notify(event)

    log(event="start", pid=os.getpid(), total=rounds * len(variants))
    for variant in variants:
        target = folder / variant
        if replay or images:
            original = Path(replay) / variant / "firmware.elf" if replay else images[variant]
            target.mkdir()
            shutil.copyfile(original, target / "firmware.elf")
            for name in ("Sensirion-LICENSE.txt", "Driver-LICENSE.txt"):
                licence = original.parent / name
                if licence.is_file():
                    shutil.copyfile(licence, target / name)
            check_elf(target / "firmware.elf", mcu_profile=mcu_profile)
            if replay and sha(target / "firmware.elf") != previous["images"][variant]:
                raise ValueError("Firmware changed during replay")
            manifests = previous.get("projects", {}) if replay else snapshots or {}
            if variant in manifests:
                copy_snapshot(original.parent, target, manifests[variant])
                info["projects"][variant] = manifests[variant]
        elif mcu_profile is not None:
            if sensor == SHT45 and not project:
                build_example(target, gcc, variant, clock_mhz=clock_mhz, mcu_profile=mcu_profile)
                info["projects"][variant] = decoder_snapshot(target)
            else:
                inputs = project or read_project(sensor.example)
                info["projects"][variant] = build_project(
                    target, gcc, inputs, address, variant=variant, clock_mhz=clock_mhz,
                    mcu_profile=mcu_profile)
        elif project or sensor != SHT45:
            inputs = project or read_project(sensor.example)
            info["projects"][variant] = build_project(target, gcc, inputs, address, variant=variant,
                                                      clock_mhz=clock_mhz)
        elif variant in ("cube", "sensirion"):
            build_cube(target, gcc, vendor=variant == "sensirion", clock_mhz=clock_mhz)
        else:
            build_example(target, gcc, variant, source=driver, clock_mhz=clock_mhz)
            info["projects"][variant] = decoder_snapshot(target)
        info["images"][variant] = sha(target / "firmware.elf")
        if signals:
            resolve_signals(target / "firmware.elf", signals)
        log(event="loaded" if replay or images else "built", variant=variant,
            sha256=info["images"][variant])
    if retest_of:
        info["retest_of"] = retest_of
        check_baseline(folder, info)
    save_json(folder / "batch.json", info)

    def perform(variant, n):
        target = folder / variant
        directory = target / f"r{n:02}"
        context = dict(variant=variant, round=n)
        process = simulate(directory, target / "firmware.elf", steps, renode,
                           lambda pid: log(event="running", pid=pid, **context),
                           sensor=sensor, address=address, signals=signals, clock_mhz=clock_mhz,
                           mcu_profile=mcu_profile)
        result = evaluate(directory, steps, process, variant, qualify, sensor, address, signals,
                          audit=True, clock_mhz=clock_mhz, mcu_profile=mcu_profile)
        save_json(directory / "evidence.json", result)
        entry = summarize(result, n)
        log(event="finish", **entry)
        return entry

    with concurrent.futures.ThreadPoolExecutor(info["jobs"]) as pool:
        futures = [pool.submit(perform, v, r) for r in range(1, rounds + 1) for v in variants]
        info["entries"] = [future.result() for future in futures]

    info["seconds"] = round(time.monotonic() - started, 3)
    info["exit"] = exit_code(info["entries"])
    save_json(folder / "result.json", info)
    try:
        check_run(folder, completing_repair=completing_repair)
    except Exception as error:
        log(event="verification_error", error=str(error))
        raise
    log(event="verified", exit=info["exit"], seconds=info["seconds"])
    return info

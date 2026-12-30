"""Compare replacement sensors on separate copies of the same board and inputs."""

import concurrent.futures
import threading
import time
from pathlib import Path

from .bench import check_bus, compare_bus
from .build import sha
from .devices import SENSORS, device
from .experiment import check_run, load_json, now, run_batch, save_json
from .scenarios import ROOT, read_steps

SWAP_SCENARIO = ROOT / "scenarios" / "swap.json"


def select_sensors(keys=None):
    keys = list(SENSORS) if keys is None else keys
    if (not isinstance(keys, list) or not 2 <= len(keys) <= len(SENSORS)
            or not all(isinstance(k, str) for k in keys) or len(set(keys)) != len(keys)):
        raise ValueError("Choose at least two different candidate sensors")
    return [device(key) for key in keys]


def conditions(sensors, occupied=None, vdd=None, period_ms=None, addresses=None):
    addresses = {} if addresses is None else addresses
    if not isinstance(addresses, dict) or set(addresses) - {s.key for s in sensors}:
        raise ValueError("Address override must refer to a selected sensor")
    return {
        "occupied": [] if occupied is None else occupied,
        "vdd": vdd, "period_ms": period_ms,
        "addresses": {s.key: s.address(addresses.get(s.key)) for s in sensors},
    }


def assemble(folder, info):
    """Rebuild the complete comparison from verified child evidence, including conflicts."""
    config = info["conditions"]
    sensors = select_sensors(info["candidates"])
    if conditions(sensors, **config) != config:
        raise ValueError("Replacement settings do not match the candidate list")
    scenario = folder / "scenario.json"
    if len(read_steps(scenario)) != info["steps"] or sha(scenario) != info["scenario_sha256"]:
        raise ValueError("Replacement scenario changed")
    entries, images, children, outcomes = [], {}, {}, {}
    preflight = {}
    versions, compilers = set(), set()
    for sensor in sensors:
        key = sensor.key
        path = folder / key
        if path.resolve().parent != folder.resolve():
            raise ValueError("Invalid candidate folder")
        # A child is a single-device test. Reject nested comparisons before recursion.
        if load_json(path / "result.json")["mode"] != "test":
            raise ValueError("Expected one test batch for each candidate")
        child = check_run(path)
        if (child.get("sensor") != key or child["address"] != config["addresses"][key]
                or child["scenario_sha256"] != info["scenario_sha256"]
                or child["rounds"] != info["rounds"] or len(child["images"]) != 1):
            raise ValueError(f"{key}: inputs, board selection or rounds differ across candidates")
        variant, digest = next(iter(child["images"].items()))
        versions.add(child["renode"])
        compilers.add(child["compiler"])
        images[key] = digest
        children[key] = {"variant": variant, "board_sha256": child["board_sha256"],
                         "model_sha256": child["model_sha256"], "run": child["run"],
                         "experiment_sha256": child["experiment_sha256"],
                         "result_sha256": sha(path / "result.json")}
        entries.extend({**entry, "variant": key} for entry in child["entries"])
        # A supplied driver may implement a longer wait than the example.
        # Use the slowest observed request in the stored microsecond trace.
        samples = []
        for item in child["entries"]:
            raw = load_json(path / variant / f"r{item['round']:02}" / "evidence.json")
            samples.extend(r for r in raw["rows"]
                           if "wait_us" in r and r["expected"] == "OK" and r["verdict"] == "PASS")
        waits = [r["wait_us"] for r in samples]
        wait_ms = max(waits) / 1000 if waits and info.get("format", 1) >= 2 else sensor.delay_ms
        # A status probe adds an address and a returned byte to this transaction.
        bus_bytes = max((len(r["tx"]) + len(r["rx"]) for r in samples), default=sensor.bus_bytes)
        preflight[key] = check_bus(config["occupied"], config["vdd"], config["period_ms"], wait_ms,
                                   sensor=sensor, address=config["addresses"][key], bus_bytes=bus_bytes)
        if info.get("format", 1) >= 2:
            preflight[key]["wait_source"] = "register_trace" if waits else "example"
        else:
            preflight[key].pop("notes")
        check = preflight[key]
        if child.get("signals") and info.get("format", 1) >= 5:
            # One observed publication per observation window is a separate
            # constraint from the estimated I2C bus occupancy.
            period = child["signals"]["period_ms"]
            check["publication_window_ms"] = period
            target = config["period_ms"]
            if target is not None:
                status = "PASS" if target >= period else "FAIL"
                check["constraints"].append({"field": "publication_window_ms", "value": target,
                                             "min": period, "result": status,
                                             "basis": "one completed sample per SRAM observation window"})
                if status == "FAIL":
                    check["verdict"] = "FAIL"
        if check["verdict"] == "FAIL":
            outcomes[key] = "CONFLICT"
        elif child["exit"] == 2:
            outcomes[key] = "BLOCKED"
        elif child["exit"] == 1:
            outcomes[key] = "FAIL"
        elif check["missing"] or not samples:
            outcomes[key] = "INCOMPLETE"
        else:
            outcomes[key] = "PASS"
    if len(versions) != 1:
        raise ValueError("Use the same Renode version for all candidates")
    # A conflict with one candidate is an expected decision. No compatible
    # candidate, failed firmware or missing evidence must remain visible to CI.
    code = 0
    if (any(entry["verdict"] == "BLOCKED" for entry in entries)
            or any(c.get("wait_source") == "example" for c in preflight.values())
            and all(entry["verdict"] == "PASS" for entry in entries)):
        code = 2
    elif (any(entry["verdict"] == "FAIL" for entry in entries)
          or all(v == "CONFLICT" for v in outcomes.values())):
        code = 1
    return {**info, "preflight": preflight, "outcomes": outcomes, "images": images,
            "children": children, "entries": entries, "exit": code,
            "renode": versions.pop(), "compiler": " / ".join(sorted(compilers))}


def check_swap(folder, index):
    batch = load_json(folder / "batch.json")
    if (batch.get("mode") != "swap" or type(batch.get("rounds")) is not int
            or not 1 <= batch["rounds"] <= 100):
        raise ValueError("Invalid comparison metadata")
    rebuilt = assemble(folder, batch)
    if batch.get("format", 1) in (1, 2):
        # Two development snapshots used older source labels. Recheck all
        # numeric limits and outcomes, with the original wording for provenance.
        for key, check in rebuilt["preflight"].items():
            saved = index["preflight"][key]
            for old, new in zip(saved["constraints"], check["constraints"], strict=True):
                new["basis"] = old["basis"]
            if key == "aht20" and saved.get("notes") and check.get("notes"):
                check["notes"] = saved["notes"]
    if rebuilt != index:
        raise ValueError("The replacement report differs from the original observations")
    return index


def run_swap(folder, steps, sensors, config, *, projects=None, images=None, signals=None, rounds=1, jobs=3,
             notify=None, replay=None, rebuild_address=False):
    started = time.monotonic()
    projects = projects or {}
    images = images or {}
    signals = signals or {}
    if not set(signals).issubset(images):
        raise ValueError("Provide one matching --image for each --signals mapping")
    keys = [s.key for s in sensors]
    select_sensors(keys)
    if not 1 <= rounds <= 100 or not 1 <= jobs <= 12:
        raise ValueError("Use 1–100 rounds and 1–12 parallel workers")
    if (projects.keys() | images.keys()) - set(keys) or projects.keys() & images.keys():
        raise ValueError("Select exactly one local project per overridden candidate")
    if replay:
        previous = check_run(replay)
        if previous["mode"] != "swap" or not set(keys).issubset(previous["candidates"]):
            raise ValueError("Replay needs candidates from the original comparison")
        for key in keys:
            if previous["conditions"]["addresses"][key] != config["addresses"][key]:
                if not rebuild_address or previous["children"][key]["variant"] != "good":
                    raise ValueError("Changing the sensor address requires a rebuilt firmware")
    for sensor in sensors:
        sensor.validate(steps)
        if sensor.key in projects and projects[sensor.key].sensor != sensor:
            raise ValueError("Driver project's sensor differs from the requested candidate")
    compare_bus(sensors, **config)
    save_json(folder / "scenario.json", [s.record() for s in steps])
    workers = min(jobs, len(keys))
    per_device = min(rounds, jobs // workers)
    info = {"run": folder.name, "created_utc": now(), "mode": "swap", "conditions": config,
            "format": 5,
            "scenario_sha256": sha(folder / "scenario.json"), "candidates": keys,
            "rounds": rounds, "steps": len(steps), "jobs": workers * per_device}
    if replay:
        info["replay_of"] = previous["run"]
    save_json(folder / "batch.json", info)
    lock = threading.Lock()

    def run_candidate(sensor):
        key = sensor.key
        project = projects.get(key)
        variant = "project" if project else "good"
        imported = None
        if key in images:
            variant = "external"
            imported = {"external": images[key]}
        original = None
        if (replay and not project and not imported
                and previous["conditions"]["addresses"][key] == config["addresses"][key]):
            original = Path(replay) / key
            variant = previous["children"][key]["variant"]
        dest = folder / key
        dest.mkdir()

        def progress(event):
            if notify:
                with lock:
                    notify({**event, "sensor": key})

        run_batch(dest, steps, [variant], rounds, per_device, project=project, replay=original, images=imported,
                  signals=signals.get(key),
                  sensor=sensor, address=config["addresses"][key], notify=progress)

    with concurrent.futures.ThreadPoolExecutor(workers) as pool:
        list(pool.map(run_candidate, sensors))
    info["seconds"] = round(time.monotonic() - started, 3)
    save_json(folder / "batch.json", info)
    result = assemble(folder, info)
    save_json(folder / "result.json", result)
    return check_run(folder)

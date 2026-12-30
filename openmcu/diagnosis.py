"""Reproduce plausible failure mechanisms from the bus, without reading variant names."""

import re
from collections import Counter

from .conversion import Calibration
from .devices import AHT20, BME280, SHT45, device
from .experiment import check_run, load_json, project_tree
from .project import local_path
from .scenarios import physical_values


def mechanisms(row, sensor, trim):
    """Return candidate causes only if the independent computation matches the failure."""
    code = row["code"]
    if code in ("EARLY_READ", "EARLY_NACK"):
        yield ("wait", f"固定等待不足，检查命令后到下一次访问之间的延时，至少留 {sensor.wait_us / 1000:g} ms。",
               row["wait_us"], sensor.wait_us, "µs")
    if code == "BAD_CRC_ACCEPTED":
        yield ("crc", "数据完整性检查失败后仍发布了读数，检查 CRC 返回值与发布路径。",
               "OK", "CRC_ERROR", "status")
    if code == "WRONG_STATUS" and row["expected"] == "BUSY":
        yield ("busy", "状态字第 7 位为 1，检查是否把旧数据当作已完成的测量。",
               row["observed"]["status"], "BUSY", "status")
    if code not in ("BYTE_ORDER", "TEMPERATURE", "HUMIDITY") or not row.get("delivered"):
        return
    raw = bytes.fromhex(row["delivered"])
    observed = row["observed"]
    if sensor == SHT45 and code == "BYTE_ORDER":
        wrong, _ = physical_values(raw[1::-1] + raw[2:])
        if wrong == observed["temp"]:
            yield ("byte_order", "温度高低字节读反可以复现输出，检查高字节左移和拼接顺序。",
                   wrong, physical_values(raw)[0], "0.01 °C")
    if sensor == AHT20:
        rh, temp = divmod(int.from_bytes(raw[1:6], "big"), 1 << 20)
        for channel, word, scale, offset, unit in (("rh",rh,10000,0,"0.01 %RH"),
                                                    ("temp",temp,20000,5000,"0.01 °C")):
            product = word * scale + (1 << 19)
            wrap = ((product & 0xFFFFFFFF) >> 20) - offset
            expected = row["reference"][channel]
            if product > 0xFFFFFFFF and observed[channel] == wrap and wrap != expected:
                yield ("overflow_" + channel, "32 位乘加溢出可复现该值，先扩展到 64 位再缩放。",
                       wrap, expected, unit)
    if sensor == BME280 and trim and code == "HUMIDITY":
        _, q10 = trim.integer_outputs(raw)
        wrong = q10 // 10
        if observed["rh"] == wrong:
            yield ("q10", "按每 1000 格换算可复现该值。Bosch 整数湿度每 1024 格对应 1 %RH。",
                   wrong, row["reference"]["rh"], "0.01 %RH")


_PATTERNS = {
    "byte_order": r"(?:temp|frame\[1\]).*<<\s*8",
    "wait": r"\b(?:delay_ms|HAL_Delay|sleep_usec|wait_us)\s*\(",
    "crc": r"(?i)crc|checksum|valid\(",
    "busy": r"(?i)busy|0x80",
    "overflow_rh": r"10000",
    "overflow_temp": r"20000",
    "q10": r"\bhumidity\b\s*/\s*10",
}


def source_sites(directory, manifest, causes):
    """Find relevant lines only in inputs recorded for this particular build."""
    if not manifest or not causes:
        return []
    root = (directory / project_tree(manifest)).resolve()
    files = list(manifest["sources"])
    if manifest.get("adapter_sha256"):
        files.insert(0, "openmcu_adapter.c")
    if manifest.get("interface") == "sht45-decoder":
        files.append("board.c")
    sites = []
    for name in files:
        if name not in manifest["files"] and not (name == "openmcu_adapter.c" and manifest.get("adapter_sha256")):
            raise ValueError("Source not included in the original snapshot")
        path = root / local_path(root, name)
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
        for number, line in enumerate(lines, 1):
            line = line.strip()
            if line.startswith(("//", "* ", "/*", "*/")):
                continue
            matched = [cause for cause in causes if re.search(_PATTERNS[cause], line)]
            if matched:
                sites.append({"file": name, "line": number, "causes": matched, "text": line[:200]})
    return sites


def diagnose(folder, variant=None, number=1, index=None, include_source=True):
    if index is None:
        index = check_run(folder)
    if variant is None and len(index["images"]) == 1:
        variant = next(iter(index["images"]))
    if variant not in index["images"] or not 1 <= number <= index["rounds"]:
        raise ValueError("Choose an existing variant and round: " + ", ".join(index["images"]))
    key = variant
    run = index["run"]
    if index["mode"] == "swap":
        folder = folder / variant
        key = index["children"][variant]["variant"]
        index = load_json(folder / "result.json")
    sensor = device(index.get("sensor", "sht45"))
    directory = folder / key
    record = load_json(directory / f"r{number:02}" / "evidence.json")
    calibration = record.get("startup", {}).get("calibration")
    trim = Calibration(**calibration) if calibration else None
    causes = {}
    failures = []
    blocked = []
    for row in record["rows"]:
        if row["verdict"] == "BLOCKED":
            blocked.append(row["index"])
        if row["verdict"] != "FAIL":
            continue
        failures.append(row["index"])
        for kind, reason, reproduced, expected, unit in mechanisms(row, sensor, trim):
            cause = causes.setdefault(kind, {"hypothesis": kind, "explanation": reason, "matches": []})
            cause["matches"].append({"step": row["index"], "reproduced": reproduced,
                                     "expected": expected, "unit": unit})
    sites = source_sites(directory, index.get("projects", {}).get(key), causes) if include_source else []
    mismatch = Counter(row["code"] for row in record["rows"] if row["verdict"] != "PASS")
    return {
        "run": run, "sensor": sensor.key, "variant": variant, "round": number,
        "sha256": index["images"][key], "verdict": record["verdict"], "issues": dict(mismatch),
        "failed_steps": failures, "blocked_steps": blocked, "hypotheses": list(causes.values()),
        "locations": sites[:12], "location_count": len(sites), "hints": record["hints"],
        "first_issue": next((row for row in record["rows"] if row["verdict"] != "PASS"), None),
    }

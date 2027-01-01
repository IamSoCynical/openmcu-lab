"""Preflight a shared I2C bus, then independently check handoff UART records."""

import math
import re
import time

from .conversion import aht_crc, hs300_stale
from .devices import AHT20, BME280, HS3001, SHT45, device
from .judge import BLOCKED, FAIL, PASS, parse_uart
from .scenarios import MAX_STEPS, Step, captured_values, valid_checksums


def check_bus(occupied, vdd=None, period_ms=None, wait_ms=None, *, sensor=SHT45, address=None,
              bus_bytes=None):
    """Assess one candidate on a direct I2C bus, independently of other candidates."""
    address = sensor.address(address)
    if bus_bytes is None:
        bus_bytes = sensor.bus_bytes
    if type(bus_bytes) is not int or bus_bytes < sensor.bus_bytes:
        raise ValueError("Invalid sample byte count")
    if not isinstance(occupied, list) or not all(isinstance(s, str) for s in occupied):
        raise ValueError("Provide a list of NAME=0x44 addresses")
    devices = {address: sensor.part}
    conflicts = []
    for arg in occupied:
        label, sep, text = arg.rpartition("=")
        if not sep or not label.strip() or not re.fullmatch(r"0[xX][0-9a-fA-F]{1,2}", text):
            raise ValueError("Use --occupied DEVICE=0x44 (7-bit hex address)")
        addr = int(text, 16)
        if not 0x08 <= addr <= 0x77:
            raise ValueError(f"{label} needs a non-reserved 7-bit I2C address")
        if addr in devices:
            conflicts.append({"address": hex(addr), "devices": [devices[addr], label]})
        else:
            devices[addr] = label
    constraints = []
    for label, value, low, high, reference in (
        ("sensor_vdd_v", vdd, sensor.min_vdd, sensor.max_vdd, sensor.reference),
        ("measurement_wait_ms", wait_ms, sensor.wait_us / 1000, None, sensor.reference),
    ):
        if value is not None:
            if type(value) not in (float, int) or not math.isfinite(value) or not 0 < value <= 1e9:
                raise ValueError(f"{label} must be finite and positive")
            fits = value >= low and (high is None or value <= high)
            constraints.append({"field": label, "value": value, "min": low, "max": high,
                                "result": PASS if fits else FAIL, "basis": reference})
    if period_ms is not None:
        if type(period_ms) not in (float, int) or not math.isfinite(period_ms) or not 0 < period_ms <= 1e9:
            raise ValueError("period_ms must be finite and positive")
        bus_us = bus_bytes * 9 * 10
        floor_ms = (max(sensor.wait_us, (wait_ms or 0) * 1000) + bus_us) / 1000
        constraints.append({"field": "period_ms", "value": period_ms, "exclusive_min": floor_ms,
                            "result": PASS if period_ms > floor_ms else FAIL,
                            "basis": f"{sensor.reference} + {bus_bytes * 9} clocks at 100 kHz"})
    notes = []
    if sensor == AHT20 and period_ms is not None and period_ms <= 1000:
        notes.append("为控制自身温升，AHT20 手册 §4.4 建议采样周期大于 1 秒。")
    failed = conflicts or any(rule["result"] == FAIL for rule in constraints)
    alternates = [hex(a) for a in sensor.addresses if a not in devices]
    return {"check": f"{sensor.part} / I2C1, {sensor.command}, fixed wait, 100 kHz",
            "sensor": sensor.key, "address": hex(address), "available_alternates": alternates,
            "bus_clocks": bus_bytes * 9, "wait_ms": wait_ms, "notes": notes,
            "missing": [key for key, value in (("vdd", vdd), ("period_ms", period_ms),
                                                ("wait_ms", wait_ms)) if value is None],
            "pin_check": ("SDO → GND" if address == 0x76 else "SDO → VDDIO")
                         if sensor == BME280 else None,
            "conflicts": conflicts, "constraints": constraints,
            "verdict": FAIL if failed else PASS, "checked": len(occupied) + 1,
            "scope": "Only stated constraints, supply at the sensor pin. Check pull-ups, "
                     "system margins and measurement accuracy on hardware."}


def compare_bus(sensors, occupied, vdd=None, period_ms=None, *, addresses=None, waits=None):
    """A replacement occupies the old slot by itself. Each device has its own delay."""
    addresses = addresses or {}
    waits = waits or {}
    results = {}
    for sensor in sensors:
        results[sensor.key] = check_bus(occupied, vdd, period_ms, waits.get(sensor.key, sensor.delay_ms),
                                        sensor=sensor, address=addresses.get(sensor.key))
    return results


def check_uart_line(text, sensor=SHT45, trim=None):
    """Check observable properties under the healthy-sampling contract."""
    item = parse_uart(text, sensor)
    if not item:
        return BLOCKED, "INVALID_OR_MISSING"
    if item["status"] == "BUS_ERROR":
        return FAIL, "BUS_ERROR"
    frame = bytes.fromhex(item["raw"])
    if sensor == AHT20 and frame[0] & 0x80:
        return FAIL, "BUSY_REPORTED" if item["status"] == "BUSY" else "BUSY_ACCEPTED"
    if sensor == BME280 and trim is None:
        return BLOCKED, "MISSING_CALIBRATION"
    if sensor == HS3001:
        crc_ok = not hs300_stale(frame)
    else:
        crc_ok = sensor == BME280 or (aht_crc(frame) if sensor == AHT20 else valid_checksums(frame))
    if not crc_ok:
        if sensor == HS3001:
            return FAIL, "STALE_REJECTED" if item["status"] == "BUSY" else "BAD_STALE_ACCEPTED"
        return FAIL, "CORRUPT_REJECTED" if item["status"] == "CRC_ERROR" else "BAD_CRC_ACCEPTED"
    if item["status"] != "OK":
        return FAIL, "VALID_DATA_REJECTED"
    try:
        temp, rh = captured_values(frame, trim)
    except ValueError:
        return BLOCKED, "INVALID_FRAME_OR_CALIBRATION"
    if not 0 <= item["rh"] <= 10000 or abs(temp - item["temp"]) > 1 or abs(rh - item["rh"]) > 1:
        return FAIL, "CONVERSION"
    return PASS, "CONSISTENT"


def review_log(path, sensor=SHT45, trim=None):
    with path.open(encoding="utf-8-sig", newline="\n") as stream:
        return review((line if line.endswith("\n") else "" for line in stream), "file", sensor, trim)


def review(lines, source, sensor=SHT45, trim=None):
    if trim is not None:
        if sensor != BME280:
            raise ValueError("Calibration applies to BME280 only")
        captured_values(bytes(8), trim)
    rows = []
    resets = 0
    for line in lines:
        text = line.rstrip("\r\n")
        if text == "READY":
            resets += 1
            if source == "file" and not rows and resets == 1:
                continue
            status, code = BLOCKED, "RESTART"
        else:
            status, code = check_uart_line(text, sensor, trim)
        rows.append({"uart": text, "verdict": status, "code": code})
    states = {row["verdict"] for row in rows}
    verdict = BLOCKED if not rows or BLOCKED in states else FAIL if FAIL in states else PASS
    return {
        "source": source, "verdict": verdict, "rows": rows, "sensor": sensor.key, "trim": trim,
        "scope": "UART consistency only, temperature and RH within one display count. "
                 "CRC on SHT45 and AHT20, status bits on HS3001. BME280 needs captured trim data.",
        "pending": ["physical reference accuracy", "electrical timing", "observed bus traffic"],
    }


def recorded_steps(data):
    """Keep the received bytes, never the driver's possibly wrong conversion."""
    if not 1 <= len(data["rows"]) <= MAX_STEPS:
        raise ValueError(f"Choose 1–{MAX_STEPS} UART samples")
    steps = []
    sensor = device(data.get("sensor", "sht45"))
    trim = data.get("trim")
    for i, row in enumerate(data["rows"], 1):
        parsed = parse_uart(row["uart"], sensor)
        if not parsed or len(parsed.get("raw", "")) != 2 * sensor.frame_bytes:
            raise ValueError(f"Record {i} needs a complete {sensor.frame_bytes}-byte frame. "
                             "Status alone cannot replay a measurement.")
        raw = parsed["raw"]
        temp, rh = captured_values(bytes.fromhex(raw), trim)
        steps.append(Step(f"串口帧 {i:02}", temp / 100, rh / 100, "frame", raw, trim))
    sensor.validate(steps)
    return steps


def acquire(port, samples):
    if not 1 <= samples <= 100:
        raise ValueError("Use 1–100 samples")
    if not re.fullmatch(r"COM[1-9]\d*|/dev/(tty[A-Za-z0-9._-]+|cu\.[A-Za-z0-9._-]+)", port, re.I):
        raise ValueError("Use a local UART device name")
    try:
        import serial
    except ImportError as error:
        raise RuntimeError("The live serial command needs pyserial") from error
    uart = serial.Serial(port=None, baudrate=115200, timeout=1.5, write_timeout=1)
    uart.dtr = False
    uart.rts = False
    uart.port = port
    with uart:
        time.sleep(0.25)
        uart.reset_input_buffer()
        for _ in range(samples):
            uart.write(b"R")
            line = uart.read_until(b"\n", size=128)
            if not line.endswith(b"\n"):
                yield ""
                break
            yield line.decode("ascii", "replace")
            time.sleep(0.1)

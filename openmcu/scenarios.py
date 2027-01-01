"""Validated input steps and the independent SHT4x data-sheet oracle."""

import json
import math
import re
from dataclasses import asdict, dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_SCENARIO = ROOT / "scenarios" / "sht45.json"
FAULTS = ("none", "temp_crc", "rh_crc", "absent", "busy", "max_delay", "frame",
          "crc", "sensor_busy")
MAX_STEPS = 64
MIN_WAIT_US = 8300


@dataclass(frozen=True)
class Step:
    name: str
    temp: float
    rh: float
    fault: str = "none"
    raw: str | None = None
    trim: str | None = None

    def __post_init__(self):
        if not isinstance(self.name, str) or not 1 <= len(self.name.strip()) <= 60:
            raise ValueError("A step needs a name of 1–60 characters")
        if not self.name.isprintable():
            raise ValueError("Scenario labels must be printable")
        if self.fault == "frame":
            if not isinstance(self.raw, str) or not re.fullmatch(r"(?:[a-fA-F0-9]{2}){4,8}", self.raw):
                raise ValueError("A captured frame needs 4, 6, 7 or 8 bytes of hex")
            if len(self.raw) == 8 and int(self.raw[:2], 16) >> 6 > 1:
                raise ValueError("HS3001 status bits 1x mean command or reset mode, not data")
            t, rh = captured_values(bytes.fromhex(self.raw), self.trim)
            if (self.temp, self.rh) != (t / 100, rh / 100):
                raise ValueError("The reference values must be derived from the recorded bytes")
        elif self.raw is not None or self.trim is not None:
            raise ValueError("Captured frames cannot be combined with fault injection")
        limits = (-40, 125)
        if self.raw:
            limits = {8: (-40, 85), 12: (-45, 130), 14: (-50, 150), 16: (-40, 85)}[len(self.raw)]
        for value, low, high, label in ((self.temp, *limits, "temp"), (self.rh, 0, 100, "rh")):
            if type(value) not in (int, float) or not low <= value <= high:
                raise ValueError(f"{label} must be a number in [{low}, {high}]")
            if not math.isclose(value, round(value, 2), abs_tol=1e-10, rel_tol=0):
                raise ValueError(f"{label} supports two decimal places")
        if self.fault not in FAULTS:
            raise ValueError(f"Unknown fault {self.fault!r}")

    def record(self):
        item = asdict(self)
        if not self.raw:
            del item["raw"]
        if not self.trim:
            del item["trim"]
        return item

    @property
    def expected_status(self):
        if self.fault in ("absent", "busy"):
            return "BUS_ERROR"
        if self.fault == "sensor_busy":
            return "BUSY"
        if self.flipped_byte:
            return "CRC_ERROR"
        if self.raw:
            raw = bytes.fromhex(self.raw)
            if len(raw) == 4:
                # HS3001 status bits: 00 valid, 01 stale (1x is rejected on input).
                return "BUSY" if raw[0] >> 6 == 1 else "OK"
            if len(raw) == 6 and not valid_checksums(raw):
                return "CRC_ERROR"
            if len(raw) == 7 and checksum(raw[:6]) != raw[6]:
                return "CRC_ERROR"
        return "OK"

    @property
    def flipped_byte(self):
        # One-based data register index, zero disables the bit flip.
        return {"temp_crc": 3, "rh_crc": 6, "crc": 7}.get(self.fault, 0)


def parse_steps(data):
    if not isinstance(data, list) or not 1 <= len(data) <= MAX_STEPS:
        raise ValueError(f"Expected 1–{MAX_STEPS} scenario steps")
    steps = []
    for i, row in enumerate(data, 1):
        try:
            steps.append(Step(**row))
        except (TypeError, ValueError) as error:
            raise ValueError(f"Step {i}: {error}") from error
    return steps


def read_steps(path=DEFAULT_SCENARIO):
    return parse_steps(json.loads(Path(path).read_text(encoding="utf-8-sig")))


def checksum(word):
    # Polynomial long division, independent of the MCU's shift-register loop.
    bits = 8 * len(word)
    remainder = (int.from_bytes(word, "big") << 8) ^ (0xFF << bits)
    for bit in range(bits + 7, 7, -1):
        if remainder & (1 << bit):
            remainder ^= 0x131 << (bit - 8)
    return remainder


def valid_checksums(frame):
    return (
        len(frame) == 6 and checksum(frame[:2]) == frame[2]
        and checksum(frame[3:5]) == frame[5]
    )


def physical_values(frame):
    """Temperature and clipped RH, in hundredths, per SHT4x §4.6."""
    t_word = int.from_bytes(frame[0:2], "big")
    rh_word = int.from_bytes(frame[3:5], "big")
    temp = round((175 * t_word / 65535 - 45) * 100)
    rh = round((125 * rh_word / 65535 - 6) * 100)
    return temp, max(0, min(10000, rh))


def captured_values(frame, trim=None):
    from .conversion import Calibration, aht_values, hs300_values
    if len(frame) == 4:
        return hs300_values(frame)
    if len(frame) == 8:
        if not isinstance(trim, str) or not re.fullmatch(r"[a-fA-F0-9]{66}", trim):
            raise ValueError("BME280 replay requires both calibration blocks, 33 bytes in hex")
        calibration = Calibration.decode(bytes.fromhex(trim))
        if not calibration.t1 or not calibration.t2 or not calibration.h2:
            raise ValueError("BME280 calibration has missing temperature or humidity coefficients")
        return calibration.values(frame)
    if trim is not None:
        raise ValueError("Calibration blocks only apply to BME280")
    if len(frame) == 7:
        if frame[0] & 0x80 or not frame[0] & 0x08:
            raise ValueError("AHT20 replay needs an idle, calibrated measurement")
        return aht_values(frame)
    if len(frame) == 6:
        return physical_values(frame)
    raise ValueError("Expected a complete frame")

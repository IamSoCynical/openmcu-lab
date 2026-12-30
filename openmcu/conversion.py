"""Reconstruct expected readings from captured bytes, independent of the ARM code."""

import struct
from dataclasses import dataclass

from .scenarios import checksum


def aht_values(frame):
    if len(frame) != 7:
        raise ValueError("AHT20 needs status, two packed 20-bit values and CRC")
    humidity, temp = divmod(int.from_bytes(frame[1:6], "big"), 1 << 20)
    return round(temp * 20000 / (1 << 20)) - 5000, round(humidity * 10000 / (1 << 20))


def aht_crc(frame):
    return len(frame) == 7 and checksum(frame[:6]) == frame[6]


def signed12(word):
    return word - 4096 if word >= 2048 else word


def divide(value, scale):
    """Signed integer division toward zero, including samples below freezing."""
    return -(abs(value) // scale) if value < 0 else value // scale


@dataclass(frozen=True)
class Calibration:
    """Temperature and humidity coefficients read from 0x88..0xA1 and 0xE1..0xE7."""
    t1: int
    t2: int
    t3: int
    h1: int
    h2: int
    h3: int
    h4: int
    h5: int
    h6: int

    @classmethod
    def decode(cls, raw):
        if len(raw) != 33:
            raise ValueError("BME280 needs both calibration blocks (26 + 7 bytes)")
        t1, t2, t3 = struct.unpack_from("<Hhh", raw)
        h2, h3, e4, e5, e6, h6 = struct.unpack_from("<hBBBBb", raw, 26)
        return cls(t1, t2, t3, raw[25], h2, h3, signed12((e4 << 4) | (e5 & 15)),
                   signed12((e6 << 4) | (e5 >> 4)), h6)

    def integer_outputs(self, frame):
        """Bosch integer compensation, using only the two channels under test."""
        if len(frame) != 8:
            raise ValueError("Expected the BME280 data block at 0xF7")
        temp = int.from_bytes(frame[3:6], "big") >> 4
        humidity = int.from_bytes(frame[6:], "big")
        linear = divide(((temp >> 3) - 2 * self.t1) * self.t2, 2048)
        squared = ((temp >> 4) - self.t1) ** 2 >> 12
        fine = linear + divide(squared * self.t3, 16384)
        temperature = max(-4000, min(8500, divide(5 * fine + 128, 256)))
        offset = fine - 76800
        base = divide((humidity << 14) - (self.h4 << 20) - self.h5 * offset + 16384, 32768)
        corr = divide(divide(self.h6 * offset, 1024) *
                      (divide(self.h3 * offset, 2048) + 32768), 1024)
        gain = divide((corr + 2097152) * self.h2 + 8192, 16384)
        scaled = base * gain
        correction = divide((divide(scaled, 32768) ** 2 // 128) * self.h1, 16)
        q10 = min(102400, max(0, scaled - correction) // 4096)
        return temperature, q10

    def values(self, frame):
        temperature, q10 = self.integer_outputs(frame)
        return temperature, (q10 * 100 + 512) // 1024


RENODE_CALIBRATION = Calibration(32768, -32768, 0, 0, 361, 0, 321, 50, 30)


def bme_stimulus_matches(step, frame):
    # Renode 1.17.1 uses artificial trim, a linear humidity ramp and an
    # inverse temperature encoder. Check the raw stimulus, not the MCU result.
    expected_adc = round(524288 + (128 - round(step.temp * 100) * 256) / 10)
    expected_humidity = int(20650 + 17900 * step.rh / 100)
    return (int.from_bytes(frame[3:6], "big") == expected_adc << 4
            and int.from_bytes(frame[6:], "big") == expected_humidity)

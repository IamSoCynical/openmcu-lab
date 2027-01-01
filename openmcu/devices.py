"""Validated single-sensor configurations for the STM32F103C8 lab."""

from dataclasses import dataclass

from .scenarios import MIN_WAIT_US, ROOT, read_steps


@dataclass(frozen=True)
class Sensor:
    key: str
    part: str
    addresses: tuple[int, ...]
    frame_bytes: int
    max_temp: int
    min_vdd: float
    max_vdd: float
    wait_us: int
    delay_ms: int
    bus_bytes: int
    faults: tuple[str, ...]
    reference: str
    command: str

    @property
    def example(self):
        return ROOT / "examples" / self.key

    @property
    def model(self):
        if self.key == "aht20":
            return ROOT / "platform" / "LabAht20.cs"
        return None

    def address(self, value=None):
        if value is None:
            return self.addresses[0]
        if type(value) is not int or value not in self.addresses:
            allowed = ", ".join(hex(a) for a in self.addresses)
            raise ValueError(f"{self.part} supports {allowed}")
        return value

    def validate(self, steps):
        if self.key == "bme280" and len({(s.trim or "").upper() for s in steps}) > 1:
            raise ValueError("Each BME280 replay needs one shared calibration for all samples")
        for i, step in enumerate(steps, 1):
            if step.raw and len(step.raw) != self.frame_bytes * 2:
                raise ValueError(f"{self.part} step {i}: expected a {self.frame_bytes}-byte frame")
            if step.fault not in self.faults:
                raise ValueError(f"{self.part} step {i}: unsupported condition {step.fault!r}")
            if not step.raw and step.temp > self.max_temp:
                raise ValueError(f"{self.part} step {i}: maximum temperature {self.max_temp} °C")

    def steps(self, path=None):
        steps = read_steps(path or ROOT / "scenarios" / (self.key + ".json"))
        self.validate(steps)
        return steps


# The byte budget counts addresses and data including ACK bits for one sample.
# It excludes device initialization, START/STOP setup, firmware and contention.
COMMON = ("none", "absent", "busy")
SHT45 = Sensor("sht45", "SHT45-AD1B", (0x44,), 6, 125, 1.08, 3.6, MIN_WAIT_US, 10, 9,
               (*COMMON, "temp_crc", "rh_crc", "max_delay", "frame"),
               "Sensirion SHT4x v7.3 · 表 4、5", "0xFD")
AHT20 = Sensor("aht20", "AHT20", (0x38,), 7, 85, 2.2, 5.5, 80000, 81, 12,
               (*COMMON, "crc", "sensor_busy", "frame"),
               "ASAIR AHT20 v1.0（2021-05）· 表 2、3、§7.4、§8", "0xAC 33 00")
BME280 = Sensor("bme280", "BME280", (0x76, 0x77), 8, 85, 1.71, 3.6, 9300, 10, 14,
                (*COMMON, "frame"), "Bosch BME280 v1.24 · §1.1、§6.2、§9.1", "0xF4 ← 0x25")
# The measurement wait covers the 33.9 ms worst-case RH+T conversion at the
# default 14-bit resolution (HS300x datasheet R36DS0010EU0701, section 6.4).
HS3001 = Sensor("hs3001", "HS3001", (0x44,), 4, 85, 2.3, 5.5, 33900, 35, 6,
                (*COMMON, "frame"), "Renesas HS300x R36DS0010EU0701（2021-08）· §6.5、6.6、6.7、7",
                "测量请求（零字节写）→ 等待 → 读 4 字节")
SENSORS = {s.key: s for s in (SHT45, AHT20, BME280, HS3001)}


def device(name):
    if not isinstance(name, str) or name not in SENSORS:
        raise ValueError("Choose a supported sensor: " + ", ".join(SENSORS))
    return SENSORS[name]


RCC_MODEL = ROOT / "platform" / "LabF103Rcc.cs"
_FAST_RCC = b"""rcc: Miscellaneous.LabF103Rcc @ sysbus 0x40021000
bitbandPeripherals: Miscellaneous.BitBanding @ sysbus <0x42000000, +0x2000000>
    peripheralBase: 0x40000000
bitbandSram: Miscellaneous.BitBanding @ sysbus <0x22000000, +0xA0000>
    peripheralBase: 0x20000000
afio: Memory.ArrayMemory @ sysbus 0x40010000
    size: 0x400
"""


def board_bytes(sensor, address, clock_mhz=8):
    """Keep the original SHT45 description byte-for-byte for historical replay."""
    data = (ROOT / "platform" / "stm32f103.repl").read_bytes()
    if type(clock_mhz) is not int or clock_mhz not in (8,72):
        raise ValueError("CPU clock must be 8 MHz HSI or 72 MHz PLL (8 MHz HSE)")
    if clock_mhz == 72:
        start = data.index(b"// Register storage")
        end = data.index(b"flashConfig:", start)
        data = (data[:start] + _FAST_RCC + data[end:]).replace(b"systickFrequency: 8000000",
                                                             b"systickFrequency: 72000000")
        data = data.replace(b"booting from flash with the 8 MHz HSI clock",
                            b"8 MHz HSE x9, fixed 72 MHz SysTick simulation")
    if sensor == SHT45:
        return data
    declaration = b"sht45: I2C.SHT45 @ i2c1 0x44"
    if data.count(declaration) != 1:
        raise ValueError("Unexpected STM32 board description")
    # Keep the AHT20/BME280 declarations byte-for-byte for historical replay.
    model = {"aht20": "I2C.LabAht20", "bme280": "I2C.BME280",
             "hs3001": "Sensors.HS3001"}[sensor.key]
    line = f"{sensor.key}: {model} @ i2c1 {sensor.address(address):#x}"
    return data.replace(declaration, line.encode("ascii"))

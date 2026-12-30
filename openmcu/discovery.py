"""Read existing IDE metadata and locate explicitly supported embedded driver layouts."""

import configparser
import os
import re
import xml.etree.ElementTree as ET
from pathlib import Path

from .build import check_elf, sha
from .signals import objects


_BOARDS = {"bluepill_f103c8": "STM32F103C8T6", "genericstm32f103c8": "STM32F103C8T6"}
_PINS = {"I2C1_SCL": "PB6", "I2C1_SDA": "PB7", "USART1_TX": "PA9", "USART1_RX": "PA10"}
_IGNORED = {".git", ".local", ".venv", "__pycache__", "node_modules", "runs", "demo"}


def target(name, chip, *, clock=None, pins=None):
    conflicts = []
    missing = []
    if not chip:
        missing.append("mcu")
    elif not re.fullmatch(r"STM32F103C8(?:T[6X]|T6TR|U[6X])?", chip, re.I):
        conflicts.append("MCU 与 STM32F103C8 实验板不匹配")
    if clock is None:
        missing.append("clock_hz")
    elif clock != 8000000:
        conflicts.append("系统时钟与实验板 8 MHz HSI 不匹配")
    for signal, pin in _PINS.items():
        actual = (pins or {}).get(signal)
        if not actual:
            missing.append(signal)
        elif actual != pin:
            conflicts.append(f"{signal} 实际为 {actual}，实验板要求 {pin}")
    return {"name": name, "mcu": chip, "clock_hz": clock, "pins": pins or {},
            "conflicts": conflicts, "unconfirmed": missing,
            "status": "CONFLICT" if conflicts else "INCOMPLETE" if missing else "MATCH"}


def integer_hz(value):
    if not value:
        return None
    digits = value.rstrip("uUlL")
    return int(digits) if re.fullmatch(r"[0-9]{1,10}", digits) else None


def read_configuration(path):
    """Only parse board hints. Never execute commands in a project description."""
    if path.stat().st_size > 4 * 1024 * 1024:
        raise ValueError(f"{path.name} exceeds the 4 MiB configuration limit")
    text = path.read_text(encoding="utf-8-sig", errors="replace")
    if path.suffix.lower() == ".ioc":
        properties = {}
        for line in text.splitlines():
            name, sep, value = line.partition("=")
            if sep:
                properties[name.strip()] = value.strip()
        pins = {}
        for field, value in properties.items():
            if field.endswith(".Signal") and value in _PINS:
                pins[value] = field.split(".", 1)[0].split("-", 1)[0]
        part = properties.get("Mcu.UserName") or properties.get("Mcu.Name")
        hz = integer_hz(properties.get("RCC.SYSCLKFreq_VALUE") or properties.get("RCC.HCLKFreq_Value"))
        return [target(path.stem, part, clock=hz, pins=pins)]
    if path.name.lower() == "platformio.ini":
        config = configparser.ConfigParser(interpolation=None, strict=False)
        try:
            config.read_string(text)
        except configparser.Error as exc:
            raise ValueError(f"Invalid PlatformIO configuration in {path.name}") from exc
        defaults = dict(config["env"]) if "env" in config else {}
        environments = []
        for name in config.sections():
            if not name.startswith("env:"):
                continue
            settings = {**defaults, **config[name]}
            board = settings.get("board", "")
            chip = settings.get("board_build.mcu") or _BOARDS.get(board.lower())
            hz = integer_hz(settings.get("board_build.f_cpu"))
            item = target(name, chip, clock=hz)
            item.update(board=board, framework=settings.get("framework"))
            environments.append(item)
        return environments
    if path.suffix.lower() in (".uvprojx", ".uvproj"):
        if "<!DOCTYPE" in text:
            raise ValueError("Only plain Keil project XML is supported")
        try:
            xml = ET.fromstring(text)
        except ET.ParseError as exc:
            raise ValueError(f"Invalid Keil XML in {path.name}") from exc
        return [target(item.findtext("TargetName", path.stem),
                       item.findtext("TargetOption/TargetCommonOption/Device"))
                for item in xml.findall(".//Targets/Target")]
    raise ValueError(f"Unknown project configuration: {path.name}")


def discover(path):
    """Return bounded, relative suggestions for the user's selected project root."""
    path = Path(path).resolve()
    if not path.exists():
        raise ValueError(f"Project does not exist: {path}")
    root = path if path.is_dir() else path.parent
    results = {"drivers": [], "configurations": [], "images": [], "limited": False}
    if path.is_file():
        files = [path]
    else:
        files = []
        for base, directories, names in os.walk(root, followlinks=False):
            folder = Path(base)
            if not folder.resolve().is_relative_to(root):
                directories.clear()
                continue
            directories[:] = sorted(d for d in directories if d not in _IGNORED)
            if ".pio" == folder.name:
                directories[:] = [d for d in directories if d == "build"]
            if len(folder.relative_to(root).parts) >= 8 and directories:
                results["limited"] = True
                directories.clear()
            files.extend(folder / name for name in sorted(names))
            if len(files) > 16000:
                files = files[:16000]
                results["limited"] = True
                break
    drivers = set()
    for file in files:
        name = file.name.lower()
        suffix = file.suffix.lower()
        if (name not in ("openmcu.json", "platformio.ini", "sht4x_i2c.c", "bme280.c", "driver_aht20.c")
                and suffix not in (".ioc", ".uvproj", ".uvprojx", ".elf", ".axf")):
            continue
        if not file.resolve().is_relative_to(root):
            continue
        relative = file.relative_to(root).as_posix()
        if name == "platformio.ini" or suffix in (".ioc", ".uvprojx", ".uvproj"):
            results["configurations"].append({"file": relative, "targets": read_configuration(file)})
        elif suffix in (".elf", ".axf"):
            try:
                check_elf(file)
                item = {"compatible_layout": True, "sha256": sha(file)}
                try:
                    symbols = objects(file)
                except ValueError:
                    symbols = {}
                item["sram_objects"] = dict(list(sorted(symbols.items()))[:150])
                item["symbol_count"] = len(symbols)
            except ValueError as error:
                item = {"compatible_layout": False, "reason": str(error)}
            results["images"].append({"file": relative, **item})
        elif name == "driver_aht20.c" and file.parent.name == "src" and file.parent != root:
            drivers.add(file.parent.parent)
        elif name != "driver_aht20.c":
            drivers.add(file.parent)
    for location in sorted(drivers):
        if any((p / "openmcu.json").is_file() for p in location.parents if p in drivers):
            continue
        results["drivers"].append(location.relative_to(root).as_posix())
    return results

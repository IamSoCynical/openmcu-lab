"""Build an explicit group of C files against the reference board in a fresh directory."""

import json
import re
import shutil
from dataclasses import dataclass
from pathlib import Path

from .build import (CONTROLS, RUNTIME, WIRING_CONTROLS, compile_elf, cube_options, firmware_choices,
                    mutate, sha)
from .profiles import linker_script, port_f4_board
from .devices import AHT20, BME280, HS3001, SHT45, Sensor, device
from .discovery import discover
from .scenarios import ROOT


def local_path(root, name, *, directory=False):
    if not isinstance(name, str) or not name.strip() or Path(name).anchor or ".." in Path(name).parts:
        raise ValueError(f"Expected a relative project path: {name!r}")
    path = (root / name).resolve()
    if not path.is_relative_to(root) or not (path.is_dir() if directory else path.is_file()):
        raise ValueError(f"Missing file or path outside project: {name!r}")
    return path.relative_to(root)


@dataclass(frozen=True)
class Project:
    root: Path
    sensor: Sensor
    sources: tuple[Path, ...]
    headers: tuple[Path, ...]
    includes: tuple[Path, ...]
    defines: dict
    license: Path | None
    transport: str
    adapter: Path | None = None
    interface: str = "openmcu"

    def files(self):
        names = [*self.sources, *self.headers]
        if self.license:
            names.append(self.license)
        return names

    def snapshot(self):
        info = {
            "sensor": self.sensor.key, "transport": self.transport,
            "sources": [p.as_posix() for p in self.sources],
            "include_dirs": [p.as_posix() for p in self.includes],
            "defines": self.defines,
            "files": {p.as_posix(): sha(self.root / p) for p in self.files()},
        }
        if self.adapter:
            info.update(interface=self.interface, adapter_sha256=sha(self.adapter))
        return info


def identify_driver(root):
    """Recognize known upstream layouts. No recursive project search or build script."""
    drivers = [
        ("bosch-bme280", BME280, "bme280.c", ("bme280.h", "bme280_defs.h"),
         ("bme280.c",), BME280.example / "adapter.c", {"BME280_64BIT_ENABLE": 1}),
        ("sensirion-sht4x", SHT45, "sht4x_i2c.c",
         ("sht4x_i2c.h", "sensirion_common.h", "sensirion_i2c.h", "sensirion_i2c_hal.h", "sensirion_config.h"),
         ("sht4x_i2c.c", "sensirion_i2c.c", "sensirion_common.c"),
         ROOT / "firmware" / "adapters" / "sensirion.c", {}),
        ("libdriver-aht20", AHT20, "src/driver_aht20.c", ("src/driver_aht20.h",),
         ("src/driver_aht20.c",), ROOT / "firmware" / "adapters" / "libdriver_aht20.c", {}),
    ]
    matches = [d for d in drivers if (root / d[2]).is_file()]
    if not matches:
        raise ValueError(f"No openmcu.json or recognized driver in {root}. "
                         "Select Bosch BME280_SensorAPI, Sensirion embedded-i2c-sht4x, LibDriver AHT20 "
                         "or provide a manifest like examples/aht20/openmcu.json.")
    if len(matches) > 1:
        raise ValueError("Multiple drivers detected. Select a manifest for one sensor.")
    name, sensor, entry, headers, sources, adapter, defines = matches[0]
    license_path = local_path(root, "LICENSE") if (root / "LICENSE").is_file() else None
    return Project(root, sensor, tuple(local_path(root, p) for p in sources),
                   tuple(local_path(root, p) for p in headers), (Path(entry).parent,),
                   defines, license_path, "register", adapter, name)


def read_project(path, *, nested=True):
    path = Path(path).resolve()
    if path.is_dir():
        if not (path / "openmcu.json").exists():
            if nested and not any((path / name).is_file()
                                  for name in ("bme280.c","sht4x_i2c.c","src/driver_aht20.c")):
                found = discover(path)
                if found["limited"]:
                    raise ValueError("Project search incomplete. Select the driver folder directly.")
                if len(found["drivers"]) == 1:
                    return read_project(path / found["drivers"][0], nested=False)
                if len(found["drivers"]) > 1:
                    raise ValueError("Multiple drivers. Select one directory: " + ", ".join(found["drivers"]))
            return identify_driver(path)
        path /= "openmcu.json"
    if not path.is_file():
        raise ValueError(f"Missing {path}. See examples/aht20/openmcu.json for a driver project.")
    root = path.parent
    data = json.loads(path.read_text(encoding="utf-8-sig"))
    keys = {"sensor", "sources", "include_dirs", "headers", "defines", "license", "transport"}
    if not isinstance(data, dict) or set(data) - keys:
        raise ValueError("Check project keys: " + ", ".join(sorted(keys)))
    sensor = device(data.get("sensor"))
    for key in ("sources", "headers", "include_dirs"):
        if not isinstance(data.get(key, []), list):
            raise ValueError(f"{key} must be a list of relative paths")
    sources = tuple(local_path(root, name) for name in data.get("sources", []))
    if not sources or len(set(sources)) != len(sources) or any(p.suffix != ".c" for p in sources):
        raise ValueError("List distinct C sources in the project, including a sensor.h adapter")
    includes = tuple(local_path(root, name, directory=True) for name in data.get("include_dirs", []))
    headers = {local_path(root, name) for name in data.get("headers", [])}
    for directory in {*includes, *(p.parent for p in sources)}:
        for header in (root / directory).glob("*.h"):
            headers.add(local_path(root, str(header.relative_to(root))))
    if any(p.suffix.lower() not in (".h", ".inc") for p in headers):
        raise ValueError("Expected project headers with .h or .inc extension")
    defines = data.get("defines", {})
    if not isinstance(defines, dict):
        raise ValueError("Use a JSON object for defines")
    for name, value in defines.items():
        if (not re.fullmatch(r"[a-zA-Z_]\w*", name, re.ASCII) or type(value) is not int
                or name in {"SENSOR_FRAME_BYTES", "SENSOR_ADDRESS", "LAB_PLL72", "EXTERNAL_MILLISECOND_TICK"}):
            raise ValueError(f"Invalid integer macro {name!r}")
    license_path = local_path(root, data["license"]) if "license" in data else None
    transport = data.get("transport", "register")
    if transport not in ("register", "cube"):
        raise ValueError("Choose register or cube for the project transport")
    return Project(root, sensor, sources, tuple(sorted(headers)), includes, defines,
                   license_path, transport)


def project_from_snapshot(root, manifest):
    """Rebuild a Project pointing at a previously verified snapshot directory."""
    root = Path(root).resolve()
    sources = tuple(Path(p) for p in manifest["sources"])
    source_names = {p.as_posix() for p in sources}
    rest = [name for name in manifest["files"]
            if name not in source_names and Path(name).suffix.lower() not in (".h", ".inc")]
    license_name = rest[0] if rest else None
    headers = tuple(sorted(Path(name) for name in manifest["files"]
                          if Path(name).suffix.lower() in (".h", ".inc")))
    adapter = root / "openmcu_adapter.c" if "adapter_sha256" in manifest else None
    return Project(root, device(manifest["sensor"]), sources, headers,
                   tuple(Path(p) for p in manifest.get("include_dirs", [])),
                   dict(manifest.get("defines", {})),
                   Path(license_name) if license_name else None,
                   manifest.get("transport", "register"), adapter,
                   manifest.get("interface", "openmcu"))


def inspect_project(path, name=None, address=None, clock_mhz=8):
    """Distinguish a reusable driver from the board and application it came with."""
    root = Path(path).resolve()
    if root.name == "openmcu.json" or (root.is_file() and root.suffix.lower() == ".json"):
        project = read_project(root)
        if name and name != project.sensor.key:
            raise ValueError("The chosen sensor does not match the project")
        return test_plan(project.sensor, address, project, clock_mhz)
    discovery = discover(root)
    choices = []
    for relative in discovery["drivers"]:
        try:
            project = read_project(root / relative, nested=False)
            choices.append({"path": relative, "sensor": project.sensor.key, "interface": project.interface})
        except (ValueError, OSError) as exc:
            choices.append({"path": relative, "error": str(exc)})
    discovery["drivers"] = choices
    discovery["scope"] = "IDE metadata and ELF layout only. ELF runs can use UART or SRAM observation."
    if len(choices) == 1 and not discovery["limited"] and "error" not in choices[0]:
        project = read_project(root / choices[0]["path"], nested=False)
        if name and name != project.sensor.key:
            raise ValueError("The chosen sensor does not match the project")
        return {**test_plan(project.sensor, address, project, clock_mhz), "discovery": discovery}
    if not choices and not discovery["images"] and not discovery["configurations"]:
        raise ValueError("No compatible driver, ELF or supported IDE metadata found")
    return {"discovery": discovery, "project": None, "sensor": name,
            "next": "Select a driver directory or an ELF with UART responses or an SRAM observation map."}


def test_plan(sensor, address, project=None, clock_mhz=8):
    """Make the selected protocol, coverage and limitations visible before a build."""
    address = sensor.address(address)
    if project and project.sensor != sensor:
        raise ValueError("This project targets a different sensor")
    covers = ["温湿度换算", "输入变化", "写地址无应答", "读地址无应答", "后续采样恢复",
              "PB6/PB7 复用开漏", "时钟使能", "100 kHz 分频与上升时间配置"]
    pending = ["上拉与实际引脚连通", "物理时序", "精度及功耗"]
    if sensor == BME280:
        covers.extend(["芯片 ID 和复位", "两段校准数据", "强制测量，三通道 ×1", "温湿度定点补偿"])
        pending.extend(["压力补偿", "其他过采样配置", "真实芯片的校准参数"])
    elif sensor == AHT20:
        covers.extend(["上电状态 0x18", "忙状态拒绝旧数据", "整帧 CRC"])
        pending.extend(["未校准器件初始化", "轮询重试策略"])
    elif sensor == HS3001:
        covers.extend(["测量请求写事务", "35 ms 转换等待", "状态位与陈旧数据拒绝"])
        pending.extend(["编程模式与分辨率设置", "实测精度"])
    else:
        covers.extend(["温度 CRC", "湿度 CRC", "固定等待时间"])
        pending.append("实际忙态轮询")
    clock = "72 MHz PLL (HSE 8 MHz)" if clock_mhz == 72 else "8 MHz HSI"
    return {
        "target": f"STM32F103C8 / {clock} / I2C1 PB6 PB7 / USART1 PA9 PA10",
        "clock_mhz": clock_mhz, "pclk1_mhz": 36 if clock_mhz == 72 else 8,
        "sensor": sensor.key, "part": sensor.part, "address": hex(address),
        "address_choices": [hex(n) for n in sensor.addresses],
        "max_temp": sensor.max_temp, "vdd_range": [sensor.min_vdd, sensor.max_vdd],
        "delay_ms": sensor.delay_ms, "bus_clocks": 9 * sensor.bus_bytes,
        "frame_bytes": sensor.frame_bytes, "min_wait_ms": sensor.wait_us / 1000,
        "command": sensor.command, "faults": list(sensor.faults),
        "reference": sensor.reference, "variants": firmware_choices(sensor),
        "project": project.snapshot() if project else None,
        "covers": covers, "pending": pending,
        "steps": [s.record() for s in sensor.steps()],
    }


def build_project(dest, gcc, project, address, *, variant="project", clock_mhz=8, mcu_profile=None):
    """Only copy project inputs. Never evaluate build scripts from a supplied project."""
    snapshot = project.snapshot()
    runtime = dest / "src"
    runtime.mkdir(parents=True, exist_ok=mcu_profile is not None)
    for name in RUNTIME:
        shutil.copyfile(ROOT / "firmware" / name, runtime / name)
    if mcu_profile is not None:
        board_path = runtime / "board.c"
        board_path.write_text(port_f4_board(board_path.read_text(encoding="utf-8"), variant),
                              encoding="utf-8")
        (runtime / "stm32f4.ld").write_text(linker_script(mcu_profile), encoding="utf-8")
    for name in project.files():
        target = dest / "project" / name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(project.root / name, target)
        if sha(target) != snapshot["files"][name.as_posix()]:
            raise ValueError(f"Source changed while copying {name}")
    if variant in CONTROLS[project.sensor.key] and variant != "good":
        if project.root != project.sensor.example.resolve():
            raise ValueError("Control edits require a bundled example")
        mutate(dest / "project", variant, CONTROLS[project.sensor.key][variant])
        snapshot["files"] = {p.as_posix(): sha(dest / "project" / p) for p in project.files()}
    if variant in WIRING_CONTROLS and mcu_profile is None:
        mutate(runtime, variant, WIRING_CONTROLS[variant], clock_mhz)
    if project.license:
        shutil.copyfile(dest / "project" / project.license, dest / "Driver-LICENSE.txt")
    if project.adapter:
        adapter = dest / "project" / "openmcu_adapter.c"
        shutil.copyfile(project.adapter, adapter)
        if sha(adapter) != snapshot["adapter_sha256"]:
            raise ValueError("Adapter changed during build")
    compile_project(dest, gcc, project, address, cube=variant == "cube", clock_mhz=clock_mhz,
                    mcu_profile=mcu_profile)
    if variant == "cube":
        snapshot["transport"] = "cube"
    return snapshot


def compile_project(dest, gcc, project, address, *, cube=False, extra_flags=(), clock_mhz=8, mcu_profile=None):
    flags = ["-Isrc", f"-DSENSOR_ADDRESS={project.sensor.address(address)}",
             f"-DSENSOR_FRAME_BYTES={project.sensor.frame_bytes}"]
    flags.extend(f"-Iproject/{p.as_posix()}" for p in project.includes)
    flags.extend(f"-D{name}={value}" for name, value in project.defines.items())
    flags.extend(extra_flags)
    sources = ["src/" + name for name in RUNTIME if name.endswith(".c")]
    sources.extend("project/" + p.as_posix() for p in project.sources)
    if project.adapter:
        sources.append("project/openmcu_adapter.c")
    if cube or project.transport == "cube":
        extra, options = cube_options(dest)
        sources.extend(extra)
        flags.extend(options)
    compile_elf(dest, gcc, sources, flags, clock_mhz, mcu_profile=mcu_profile,
                ld_script="src/stm32f4.ld" if mcu_profile is not None else "src/stm32f103.ld")

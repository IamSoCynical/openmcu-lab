"""Build the example and isolated control specimens. No source edits in place."""

import difflib
import hashlib
import os
import shutil
import struct
import subprocess
import sys
from pathlib import Path

from .devices import AHT20, BME280, HS3001, SHT45
from .profiles import linker_script, port_f4_board
from .scenarios import ROOT

# Each edit produces an actual Cortex-M ELF. The oracle never reads this table.
MUTATIONS = {
    "good": None,
    "swapped": ("sht45.c", "(frame[0] << 8) | frame[1]", "(frame[1] << 8) | frame[0]"),
    "stuck": ("sht45.c", "    return true;", "    reading->temperature_centi = 2500;\n    return true;"),
    "skip_crc": ("sht45.c", "return false;", "/* intentionally continue with damaged data */"),
    "early": ("board.c", "delay_ms(10);", "delay_ms(1);"),
    "silent": ("board.c", "USART_DR = (unsigned char)ch;", "(void)ch;"),
}
RUNTIME = ("startup.c", "board.c", "main.c", "memory.c", "board.h", "sensor.h", "stm32f103.ld")
SOURCES = (*RUNTIME, "sht45_adapter.c", "sht45.c", "sht45.h")
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)

# Edits apply only to isolated copies of the lab adapter, never to Bosch sources.
_STUCK = ("adapter.c", "    return SAMPLE_OK;", "    reading->temperature_centi = 2500;\n    return SAMPLE_OK;")
_SILENT = ("../src/board.c", *MUTATIONS["silent"][1:])
CONTROLS = {
    SHT45.key: MUTATIONS,
    AHT20.key: {
        "good": None, "stuck": _STUCK, "silent": _SILENT,
        "early": ("adapter.c", "delay_ms(81);", "delay_ms(1);"),
        "skip_crc": ("adapter.c", "if (!aht20_valid(frame))", "if (false)"),
        "ignore_busy": ("adapter.c", "if (frame[0] & 0x80)", "if (false)"),
        "overflow": ("aht20.c", "humidity * 10000ull", "humidity * 10000u"),
    },
    BME280.key: {
        "good": None, "stuck": _STUCK, "silent": _SILENT,
        "early": ("adapter.c", "delay_ms(10);", "delay_ms(1);"),
        "scale": ("adapter.c", "(data.humidity * 100u + 512u) / 1024u", "data.humidity / 10u"),
    },
    # The 14-bit conversion needs 33.9 ms; the early control reads after 1 ms.
    # The stuck control masks at the baseline: 25 °C decodes to 25.01 °C here.
    HS3001.key: {
        "good": None,
        "stuck": ("adapter.c", "    return SAMPLE_OK;",
                  "    reading->temperature_centi = 2501;\n    return SAMPLE_OK;"),
        "silent": _SILENT,
        "early": ("adapter.c", "delay_ms(35);", "delay_ms(1);"),
        "swapped": ("hs3001.c", "(((frame[2] << 8) | frame[3]) >> 2) & 0x3FFFu",
                    "(((frame[3] << 8) | frame[2]) >> 2) & 0x3FFFu"),
        "ignore_status": ("adapter.c", "if (hs3001_stale(frame))", "if (false)"),
    },
}
WIRING_CONTROLS = {
    "push_pull": ("board.c", "0xFF000000u", "0xBB000000u"),
    "no_clock": ("board.c", "RCC_APB1ENR |= 1u << 21;", "RCC_APB1ENR &= ~(1u << 21);"),
    "divider": ("board.c", "I2C_CCR = 40u;", "I2C_CCR = 80u;"),
    "rise": ("board.c", "I2C_TRISE = 9u;", "I2C_TRISE = 5u;"),
    # Register values from the other clock profile. The 72 MHz build swaps the pair.
    "clock_values": ("board.c", "I2C_CR2 = 8u;", "I2C_CR2 = 36u;"),
}


def firmware_choices(sensor):
    choices = [*CONTROLS[sensor.key], *WIRING_CONTROLS, "cube"]
    if sensor == SHT45:
        choices.append("sensirion")
    return choices


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def find_tool(env_key, name, candidates):
    if os.environ.get(env_key):
        candidates = [Path(os.environ[env_key])]
    else:
        normal = shutil.which(name)
        if normal:
            return Path(normal).resolve()
    for path in candidates:
        if path.is_file():
            return path.resolve()
    raise FileNotFoundError(f"Missing {name}. Set {env_key} to its executable path.")


def platformio_roots():
    # PlatformIO frequently keeps its own Python environment beside packages/.
    dirs = [Path(sys.executable).parent.parent.parent]
    profile = os.environ.get("USERPROFILE") or os.environ.get("HOME")
    if profile:
        dirs.append(Path(profile) / ".platformio")
    if os.getenv("PLATFORMIO_CORE_DIR"):
        dirs.insert(0, Path(os.environ["PLATFORMIO_CORE_DIR"]))
    pio = shutil.which("pio")
    if pio:
        dirs.append(Path(pio).resolve().parent.parent.parent)
    return dirs


def find_gcc():
    exe = "arm-none-eabi-gcc" + (".exe" if os.name == "nt" else "")
    installed = (path / "packages" / "toolchain-gccarmnoneeabi" / "bin" / exe
                 for path in platformio_roots())
    return find_tool("ARM_GCC", exe, installed)


def find_renode():
    folder = ROOT / ".local" / "renode_1.17.1-portable"
    if not os.getenv("RENODE") and (folder / "renode.exe").is_file():
        return folder / "renode.exe"
    return find_tool("RENODE", "renode", [folder / "renode.exe", folder / "renode"])


def version(tool):
    res = subprocess.run([str(tool), "--version"], capture_output=True, timeout=30,
                         check=True, creationflags=NO_WINDOW)
    output = (res.stdout or res.stderr).decode("utf-8", "replace").strip()
    if not output:
        raise RuntimeError(f"No version returned by {tool.name}")
    return output.splitlines()[0]


def check_elf(path, mcu_profile=None):
    if mcu_profile is not None:
        return _check_profile_elf(path, mcu_profile)
    return _check_elf_f103(path)


def _check_profile_elf(path, prof):
    flash_low, flash_high = prof["flash_origin"], prof["flash_origin"] + prof["flash_kb"] * 1024
    ram_low, ram_high = prof["ram_origin"], prof["ram_origin"] + prof["ram_kb"] * 1024
    with Path(path).open("rb") as stream:
        header = stream.read(52)
        if len(header) != 52 or header[:6] != b"\x7fELF\x01\x01":
            raise ValueError("Expected a little-endian 32-bit ARM ELF")
        kind, machine = struct.unpack_from("<HH", header, 16)
        entry, offset = struct.unpack_from("<II", header, 24)
        size, count = struct.unpack_from("<HH", header, 42)
        if (kind, machine) != (2, 40) or not flash_low <= entry < flash_high:
            raise ValueError(f"Expected a linked ARM executable for {prof['key']} flash")
        length = os.fstat(stream.fileno()).st_size
        if size != 32 or not count or offset + size * count > length:
            raise ValueError("Invalid program header table")
        vectors = None
        for i in range(count):
            stream.seek(offset + i * size)
            kind, file_pos, vma, lma, nbytes, memory, _, _ = struct.unpack("<8I", stream.read(32))
            if kind != 1:
                continue
            in_flash = flash_low <= vma and vma + memory <= flash_high
            in_ram = ram_low <= vma and vma + memory <= ram_high
            if not (in_flash or in_ram) or nbytes > memory or file_pos + nbytes > length:
                raise ValueError("Truncated or out-of-range load segment for MCU profile")
            if nbytes and (lma < flash_low or lma + nbytes > flash_high):
                raise ValueError("Only flash-loaded firmware is supported for MCU profile")
            if lma == flash_low and nbytes >= 8:
                stream.seek(file_pos)
                vectors = struct.unpack("<II", stream.read(8))
        if not vectors or not ram_low < vectors[0] <= ram_high:
            raise ValueError("Missing or incompatible stack pointer in the boot vector")
        if not flash_low < vectors[1] < flash_high or not (vectors[1] & 1):
            raise ValueError("The Cortex-M reset vector must point to Thumb code in flash")


def _check_elf_f103(path):
    with Path(path).open("rb") as stream:
        header = stream.read(52)
        if len(header) != 52 or header[:6] != b"\x7fELF\x01\x01":
            raise ValueError("Expected a little-endian 32-bit ARM ELF")
        kind, machine = struct.unpack_from("<HH", header, 16)
        entry, offset = struct.unpack_from("<II", header, 24)
        size, count = struct.unpack_from("<HH", header, 42)
        if (kind, machine) != (2, 40) or not 0x08000000 <= entry < 0x08010000:
            raise ValueError("Expected a linked ARM executable for STM32F103C8 flash")
        length = os.fstat(stream.fileno()).st_size
        if size != 32 or not count or offset + size * count > length:
            raise ValueError("Invalid program header table")
        vectors = None
        for i in range(count):
            stream.seek(offset + i * size)
            kind, file_pos, vma, lma, nbytes, memory, _, _ = struct.unpack("<8I", stream.read(32))
            if kind != 1:
                continue
            in_flash = 0x08000000 <= vma and vma + memory <= 0x08010000
            in_ram = 0x20000000 <= vma and vma + memory <= 0x20005000
            if not (in_flash or in_ram) or nbytes > memory or file_pos + nbytes > length:
                raise ValueError("Truncated or out-of-range STM32F103C8 load segment")
            if nbytes and (lma < 0x08000000 or lma + nbytes > 0x08010000):
                raise ValueError("Only flash-loaded firmware is supported")
            if lma == 0x08000000 and nbytes >= 8:
                stream.seek(file_pos)
                vectors = struct.unpack("<II", stream.read(8))
        if not vectors or not 0x20000000 < vectors[0] <= 0x20005000:
            raise ValueError("Missing or incompatible stack pointer in the boot vector")
        if not 0x08000000 < vectors[1] < 0x08010000 or not (vectors[1] & 1):
            raise ValueError("The Cortex-M reset vector must point to Thumb code in flash")


def copy_example(dest, variant, source=None, clock_mhz=8):
    dest.mkdir(parents=True)
    for name in SOURCES:
        shutil.copyfile(ROOT / "firmware" / name, dest / name)
    if source:
        shutil.copyfile(source, dest / "sht45.c")
        return
    mutation = WIRING_CONTROLS[variant] if variant in WIRING_CONTROLS else MUTATIONS[variant]
    mutate(dest, variant, mutation, clock_mhz)


def mutate(dest, variant, mutation, clock_mhz=8):
    if mutation is None:
        return
    name, before, after = mutation
    if clock_mhz == 72 and variant == "divider":
        before, after = "I2C_CCR = 180u;", "I2C_CCR = 360u;"
    if clock_mhz == 72 and variant == "rise":
        before, after = "I2C_TRISE = 37u;", "I2C_TRISE = 9u;"
    if clock_mhz == 72 and variant == "clock_values":
        before, after = after, before
    target = dest / name
    original = target.read_bytes().decode("utf-8")
    if original.count(before) != 1:
        raise ValueError(f"Expected one edit site for {variant} in {name}")
    changed = original.replace(before, after)
    target.write_bytes(changed.encode("utf-8"))
    diff = difflib.unified_diff(original.splitlines(True), changed.splitlines(True),
                                fromfile=f"a/{name}", tofile=f"b/{name}")
    (dest.parent / "control.diff").write_bytes("".join(diff).encode("utf-8"))


def compile_elf(dest, gcc, sources, flags=(), clock_mhz=8, mcu_profile=None, ld_script="src/stm32f103.ld"):
    debug = ["-g"] if os.getenv("OPENMCU_STRIP_DEBUG") != "1" else ["-Wl,--strip-debug"]
    cpu = mcu_profile["cpu"] if mcu_profile is not None else "cortex-m3"
    cmd = [
        str(gcc), f"-mcpu={cpu}", "-mthumb", "-std=gnu11", "-Os", *debug,
        "-ffreestanding", "-fno-builtin", "-Wall", "-Wextra", "-Werror",
        "-ffunction-sections", "-fdata-sections", "-nostdlib", "-Wl,--gc-sections",
        "-fdebug-prefix-map=" + str(dest.resolve()) + "=.",
        "-ffile-prefix-map=" + str(dest.resolve()) + "=.", "-T", ld_script,
        *(["-DLAB_PLL72"] if clock_mhz == 72 and mcu_profile is None else []),
        *flags, *sources, "-lgcc", "-o", "firmware.elf"
    ]
    with (dest / "build.log").open("wb") as out:
        out.write((" ".join(cmd) + "\n").encode())
        out.flush()
        proc = subprocess.run(cmd, cwd=dest, stdout=out, stderr=subprocess.STDOUT,
                              timeout=75, creationflags=NO_WINDOW)
    if proc.returncode:
        lines = (dest / "build.log").read_text(encoding="utf-8", errors="replace").splitlines()[1:]
        failures = [line for line in lines if "error:" in line or "undefined reference" in line]
        detail = "\n".join((failures or lines)[:4])[:1200]
        raise RuntimeError(f"ARM GCC failed. See {dest / 'build.log'}\n{detail}")
    check_elf(dest / "firmware.elf", mcu_profile=mcu_profile)


def build_example(dest, gcc, variant, source=None, clock_mhz=8, mcu_profile=None):
    if mcu_profile is not None:
        return build_profile_example(dest, gcc, variant, mcu_profile)
    copy_example(dest / "src", variant, source, clock_mhz)
    compile_elf(dest, gcc, ["src/" + name for name in SOURCES if name.endswith(".c")], clock_mhz=clock_mhz)


def build_profile_example(dest, gcc, variant, prof):
    if variant not in prof["variants"]:
        raise ValueError(f"Variant {variant!r} is not supported by MCU profile {prof['key']}")
    src = dest / "src"
    src.mkdir(parents=True, exist_ok=True)
    for name in SOURCES:
        shutil.copyfile(ROOT / "firmware" / name, src / name)
    board_path = src / "board.c"
    board_path.write_text(port_f4_board(board_path.read_text(encoding="utf-8"), variant), encoding="utf-8")
    if variant in MUTATIONS and MUTATIONS[variant] is not None:
        mutate(src, variant, MUTATIONS[variant], clock_mhz=8)
    (src / "stm32f4.ld").write_text(linker_script(prof), encoding="utf-8")
    compile_elf(dest, gcc, ["src/" + name for name in SOURCES if name.endswith(".c")],
                mcu_profile=prof, ld_script="src/stm32f4.ld")


def find_cube():
    packages = [p / "packages" / "framework-stm32cubef1" for p in platformio_roots()]
    if os.getenv("STM32CUBE_F1"):
        packages = [Path(os.environ["STM32CUBE_F1"])]
    for package in packages:
        drivers = package.resolve() / "Drivers"
        if (drivers / "STM32F1xx_HAL_Driver" / "Src" / "stm32f1xx_hal_i2c.c").is_file():
            return drivers
    raise FileNotFoundError("Set STM32CUBE_F1 to the local STM32CubeF1 package root.")


def cube_options(dest):
    drivers = find_cube()
    hal = drivers / "STM32F1xx_HAL_Driver"
    cmsis = drivers / "CMSIS"
    device = cmsis / "Device" / "ST" / "STM32F1xx"
    for name in ("board.c", "stm32f1xx_hal_conf.h"):
        shutil.copyfile(ROOT / "firmware" / "cube" / name, dest / "src" / name)
    flags = ["-DSTM32F103xB", "-DUSE_HAL_DRIVER", "-Isrc", f"-I{hal / 'Inc'}",
             f"-I{cmsis / 'Include'}", f"-I{device / 'Include'}"]
    sources = [str(device / "Source" / "Templates" / "system_stm32f1xx.c")]
    for suffix in ("", "_cortex", "_gpio", "_rcc", "_i2c", "_uart", "_dma"):
        sources.append(str(hal / "Src" / f"stm32f1xx_hal{suffix}.c"))
    return sources, flags


def build_cube(dest, gcc, *, vendor=False, clock_mhz=8):
    copy_example(dest / "src", "good")
    sources, flags = cube_options(dest)
    sources.extend("src/" + name for name in SOURCES if name.endswith(".c"))
    if vendor:
        local = ROOT / ".local" / "embedded-i2c-sht4x"
        bundled = ROOT / "examples" / "sht45" / "sensirion"
        sensor = Path(os.getenv("SHT4X_DIR", local if local.exists() else bundled)).resolve()
        if not (sensor / "sht4x_i2c.c").is_file():
            raise FileNotFoundError("Set SHT4X_DIR to embedded-i2c-sht4x v1.1.0")
        flags.extend(["-DUSE_SENSIRION", f"-I{sensor}"])
        shutil.copyfile(ROOT / "firmware" / "cube" / "vendor.c", dest / "src" / "sht45.c")
        for name in ("sht4x_i2c.c", "sensirion_i2c.c", "sensirion_common.c"):
            sources.append(str(sensor / name))
        shutil.copyfile(sensor / "LICENSE", dest / "Sensirion-LICENSE.txt")
    compile_elf(dest, gcc, sources, flags, clock_mhz)

"""Run one experiment in a fresh, headless Renode instance."""

import os
import shutil
import subprocess
import time

from .build import NO_WINDOW
from .devices import AHT20, BME280, HS3001, SHT45, RCC_MODEL, board_bytes
from .profiles import F4_INSPECT, OTYPER_HOOK
from .scenarios import MIN_WAIT_US, ROOT
from .signals import observe_window, parse_signals

# Capture the otherwise unmodelled timing writes and the configuration in
# effect at the first access to DR. No status registers are read by this hook.
INSPECT_I2C = '''
if offset in (0x4, 0x1C, 0x20):
    self.InfoLog('LAB CFG {0} {1}', int(offset), int(value))
if offset == 0x10 and not globals().get('sampled', False):
    sampled = True
    r = lambda address: int(machine.SystemBus.ReadDoubleWord(address))
    self.InfoLog('LAB GPIO {0} {1} {2} {3} {4} {5}', r(0x40021018), r(0x4002101C), r(0x40010C00), r(0x40021004), int(self.ReadDoubleWord(0)), int(self.ReadDoubleWord(4)))
'''

# Keep both sides of any modification as evidence.
# Every step starts with a fresh hook scope. A missing part NACKs the write
# address. A forced busy response NACKs the read address after a valid command.
# Either NACK uses an unpopulated address on the isolated virtual bus.
WRITE_HOOK = '''
$write_{mode} = """
from System import UInt64
{inspect}
if offset == 0x10:
    clock = int(machine.ElapsedVirtualTime.TimeElapsed.TotalMicroseconds)
    previous = int(value)
    if previous == {nack_byte}:
        value = UInt64(previous ^ 2)
    self.InfoLog('LAB TX {{0}} {{1}} {{2}}', previous, int(value), clock)
"""
'''

# The stock model provides data immediately. In this experiment only, make
# reads earlier than the selected worst-case conversion delay hit an empty slot.
# These timestamps are virtual CPU register accesses, not physical I2C edges.
WAIT_HOOK = '''
$write_max_delay = """
from System import UInt64
{inspect}
if offset == 0x10:
    clock = int(machine.ElapsedVirtualTime.TimeElapsed.TotalMicroseconds)
    previous = int(value)
    if previous == 0xFD:
        ready_at = clock + {wait_us}
    elif previous == 0x89 and clock < globals().get('ready_at', 0):
        value = UInt64(0x8B)
    self.InfoLog('LAB TX {{0}} {{1}} {{2}}', previous, int(value), clock)
"""
'''

READ_HOOK = '''
$read_{index} = """
from System import UInt64
if offset == 0x10:
    ix = globals().get('ix', 0) + 1
    original = int(value)
    if ix == {index}:
        value = UInt64(original ^ 1)
    self.InfoLog('LAB RX {{0}} {{1}} {{2}}', ix, original, int(value))
"""
'''

# Replay the exact bytes captured by an existing driver, including a bad CRC.
# Only a validated list of integers is inserted in the monitor script.
FRAME_HOOK = '''
$captured = """
from System import UInt64
if offset == 0x10:
    ix = globals().get('ix', 0) + 1
    old = int(value)
    position = {position}
    if 1 <= position <= {length}:
        value = UInt64({octets}[position - 1])
    self.InfoLog('LAB RX {{0}} {{1}} {{2}}', ix, old, int(value))
"""
'''

# AHT20 may be read directly or with a separate status probe. Flip the
# last CRC byte only after the actual model has served the relevant read.
AHT_CRC_HOOK = '''
$read_7 = """
from System import UInt64
if offset == 0x10:
    ix = globals().get('ix', 0) + 1
    original = int(value)
    if ix == 6 + machine['sysbus.i2c1.aht20'].ReadsSinceTrigger:
        value = UInt64(original ^ 1)
    self.InfoLog('LAB RX {0} {1} {2}', ix, original, int(value))
"""
'''


def captured_hook(raw, position="ix"):
    octets = list(bytes.fromhex(raw))
    return FRAME_HOOK.format(octets=octets, position=position, length=len(octets))


def window(index, ms, signals):
    if signals:
        return observe_window(index, signals)
    name = "boot" if index == 0 else f"{index:02}"
    return [
        f"sysbus.usart1 CreateFileBackend $ORIGIN/{name}.uart",
        *(["sysbus.usart1 WriteChar 0x52"] if index else []),
        f'emulation RunFor "0.{ms:03d}"',
        f"sysbus.usart1 CloseFileBackend $ORIGIN/{name}.uart",
    ]


def profile_board_bytes(sensor, address, prof):
    data = (ROOT / "platform" / prof["repl"]).read_bytes()
    if sensor == SHT45:
        return data
    decl = b"sht45: I2C.SHT45 @ i2c1 0x44"
    model = {"aht20": "I2C.LabAht20", "bme280": "I2C.BME280",
             "hs3001": "Sensors.HS3001"}[sensor.key]
    line = f"{sensor.key}: {model} @ i2c1 {sensor.address(address):#x}".encode("ascii")
    if data.count(decl) != 1:
        raise ValueError("Unexpected profile repl sensor declaration")
    return data.replace(decl, line)


def script(steps, sensor=SHT45, address=None, signals=None, clock_mhz=8, mcu_profile=None):
    sensor.validate(steps)
    if mcu_profile is not None:
        addr = sensor.address(address)
        if sensor.key not in mcu_profile["sensor_keys"] or signals is not None:
            raise ValueError(f"MCU profile supports {mcu_profile['sensor_keys']} with bus observation only")
        if clock_mhz != 8:
            raise ValueError("MCU profile clock is fixed (16 MHz HSI); --clock 72 applies to stm32f103 only")
        base = script(steps, sensor, addr, signals, clock_mhz)
        if INSPECT_I2C.strip() not in base:
            raise AssertionError("Stock I2C inspect block missing")
        resc = base.replace(INSPECT_I2C.strip(), F4_INSPECT)
        resc = resc.replace('log "LAB AUDIT 1"', 'log "LAB AUDIT 1"\n' + OTYPER_HOOK, 1)
        return resc.replace("sysbus.cpu PerformanceInMips 8",
                            f"sysbus.cpu PerformanceInMips {mcu_profile['mips']}")
    if clock_mhz not in (8,72):
        raise ValueError("Unsupported clock profile")
    if clock_mhz == 72:
        contents = script(steps, sensor, address, signals)
        return (contents.replace("mach create\n", "mach create\ninclude $ORIGIN/LabF103Rcc.cs\n", 1)
                .replace("sysbus.cpu PerformanceInMips 8", "sysbus.cpu PerformanceInMips 72"))
    if signals is not None:
        parse_signals(signals)
        if any(s.expected_status not in signals["codes"] for s in steps):
            raise ValueError("A required status is missing from the observation map")
    if sensor != SHT45:
        return peripheral_script(steps, sensor, sensor.address(address), signals)
    lines = [
        "mach create",
        "machine LoadPlatformDescription $ORIGIN/lab.repl",
        "sysbus LoadELF $ORIGIN/firmware.elf",
        "sysbus.cpu PerformanceInMips 8",
        "sysbus.i2c1 I2CReadCount 6",
        'log "LAB AUDIT 1"',
        WRITE_HOOK.format(mode="normal", nack_byte=-1, inspect=INSPECT_I2C),
        WRITE_HOOK.format(mode="absent", nack_byte=0x88, inspect=INSPECT_I2C),
        WRITE_HOOK.format(mode="busy", nack_byte=0x89, inspect=INSPECT_I2C),
        "sysbus SetHookBeforePeripheralWrite sysbus.i2c1 $write_normal",
        *window(0, 10, signals),
        'sysbus SetHookBeforePeripheralWrite sysbus.i2c1 ""',
        READ_HOOK.format(index=0),
        READ_HOOK.format(index=3),
        READ_HOOK.format(index=6),
    ]
    if any(step.fault == "max_delay" for step in steps):
        lines.append(WAIT_HOOK.format(wait_us=MIN_WAIT_US, inspect=INSPECT_I2C))
    for n, step in enumerate(steps, 1):
        mode = step.fault if step.fault in ("absent", "busy", "max_delay") else "normal"
        read_hook = f"$read_{step.flipped_byte}"
        if step.raw:
            lines.append(captured_hook(step.raw))
            read_hook = "$captured"
        # Only bounded numbers enter the monitor, never file paths or free text.
        lines.extend([
            f'log "LAB CASE {n}"',
            f"sysbus.i2c1.sht45 Temperature {step.temp:.2f}",
            f"sysbus.i2c1.sht45 Humidity {step.rh:.2f}",
            f"sysbus SetHookBeforePeripheralWrite sysbus.i2c1 $write_{mode}",
            f"sysbus SetHookAfterPeripheralRead sysbus.i2c1 {read_hook}",
            *window(n, 30, signals),
            'sysbus SetHookBeforePeripheralWrite sysbus.i2c1 ""',
            'sysbus SetHookAfterPeripheralRead sysbus.i2c1 ""',
        ])
    return "\n".join(lines + ['log "LAB FINISHED"', ""])


def peripheral_script(steps, sensor, address, signals):
    lines = ["mach create"]
    if sensor.model:
        lines.append("include $ORIGIN/LabAht20.cs")
    startup_hook = "$read_0"
    if steps[0].trim:
        # Chip ID and device status are received before calibration bytes.
        lines.append(captured_hook(steps[0].trim, "ix - 2"))
        startup_hook = "$captured"
    # BME280 is register-based. With a one-byte FIFO the controller fetches
    # additional bytes as needed for 1, 7, 8 and 26-byte reads. HS3001 always
    # serves one four-byte frame per Read call, so every burst consumes
    # exactly one model frame and no bytes linger between transactions.
    boot_ms = 530 if sensor == AHT20 else 100 if sensor == HS3001 else 30
    lines.extend([
        "machine LoadPlatformDescription $ORIGIN/lab.repl",
        "sysbus LoadELF $ORIGIN/firmware.elf",
        "sysbus.cpu PerformanceInMips 8",
        "sysbus.i2c1 I2CReadCount 4" if sensor == HS3001 else "sysbus.i2c1 I2CReadCount 1",
        'log "LAB AUDIT 1"',
        WRITE_HOOK.format(mode="normal", nack_byte=-1, inspect=INSPECT_I2C),
        WRITE_HOOK.format(mode="absent", nack_byte=address << 1, inspect=INSPECT_I2C),
        WRITE_HOOK.format(mode="busy", nack_byte=(address << 1) | 1, inspect=INSPECT_I2C),
        READ_HOOK.format(index=0),
        AHT_CRC_HOOK if sensor == AHT20 else READ_HOOK.format(index=sensor.frame_bytes),
        "sysbus SetHookBeforePeripheralWrite sysbus.i2c1 $write_normal",
        f"sysbus SetHookAfterPeripheralRead sysbus.i2c1 {startup_hook}",
        *window(0, boot_ms, signals),
        'sysbus SetHookBeforePeripheralWrite sysbus.i2c1 ""',
        'sysbus SetHookAfterPeripheralRead sysbus.i2c1 ""',
    ])
    target = f"sysbus.i2c1.{sensor.key}"
    if sensor == AHT20:
        lines.append("sysbus.i2c1 I2CReadCount 7")
    for n, step in enumerate(steps, 1):
        mode = step.fault if step.fault in ("absent", "busy") else "normal"
        lines.extend([
            f'log "LAB CASE {n}"',
            f"{target} Temperature {step.temp:.2f}",
            f"{target} Humidity {step.rh:.2f}",
        ])
        if sensor == AHT20:
            lines.append(f"{target} ForceBusy {str(step.fault == 'sensor_busy').lower()}")
        if sensor == BME280:
            lines.append(f"{target} Pressure 1000")
        read_hook = f"$read_{step.flipped_byte}"
        if step.raw:
            position = "ix"
            if sensor == AHT20:
                position = "ix - machine['sysbus.i2c1.aht20'].ReadsSinceTrigger + 1"
            lines.append(captured_hook(step.raw, position))
            read_hook = "$captured"
        lines.extend([
            f"sysbus SetHookBeforePeripheralWrite sysbus.i2c1 $write_{mode}",
            f"sysbus SetHookAfterPeripheralRead sysbus.i2c1 {read_hook}",
            *window(n, sensor.delay_ms + 25, signals),
            'sysbus SetHookBeforePeripheralWrite sysbus.i2c1 ""',
            'sysbus SetHookAfterPeripheralRead sysbus.i2c1 ""',
        ])
        if sensor == BME280 and step.fault == "busy":
            # The stock model retains a pending 0xF7 pointer after a STOP.
            # A redirected read never consumes it. Discard it on the model
            # side, outside the CPU observation, to avoid corrupting the next write.
            lines.extend(['log "LAB MODEL release BME280 register pointer"',
                          f"{target} Read 1", f"{target} FinishTransmission"])
    return "\n".join(lines + ['log "LAB FINISHED"', ""])


def simulate(directory, elf, steps, renode, on_launch=None, *, sensor=SHT45, address=None, signals=None,
             clock_mhz=8, mcu_profile=None):
    directory.mkdir(parents=True)
    shutil.copyfile(elf, directory / "firmware.elf")
    board = (board_bytes(sensor, address, clock_mhz) if mcu_profile is None
             else profile_board_bytes(sensor, address, mcu_profile))
    (directory / "lab.repl").write_bytes(board)
    if clock_mhz == 72 and mcu_profile is None:
        shutil.copyfile(RCC_MODEL, directory / RCC_MODEL.name)
    if sensor.model:
        shutil.copyfile(sensor.model, directory / sensor.model.name)
    (directory / "lab.resc").write_text(script(steps, sensor, address, signals, clock_mhz, mcu_profile=mcu_profile),
                                        encoding="ascii")
    # AntShell saves a monitor history even when --disable-gui is used.
    # Sharing its default file can abort concurrent sessions on Windows.
    (directory / "config.ini").write_text(
        "[general]\ncollapse-repeated-log-entries = False\n"
        f"history-path = {(directory / 'history').resolve().as_posix()}\n"
        "[monitor]\nbreak-script-on-exception = True\n", encoding="utf-8"
    )
    command = [
        str(renode), "--plain", "--disable-gui", "--port", "-1",
        "--config", str((directory / "config.ini").resolve()),
        "-e", "include @lab.resc", "-e", "quit"
    ]
    start = time.monotonic()
    timed_out = False
    env = dict(os.environ, DOTNET_CLI_TELEMETRY_OPTOUT="1", OMP_NUM_THREADS="1")
    with (directory / "renode.log").open("wb") as out:
        with subprocess.Popen(command, cwd=directory, stdin=subprocess.DEVNULL,
                              stdout=out, stderr=subprocess.STDOUT, env=env,
                              creationflags=NO_WINDOW) as proc:
            try:
                if on_launch:
                    on_launch(proc.pid)
                proc.wait(timeout=55 + len(steps) * 4)
            except subprocess.TimeoutExpired:
                timed_out = True
                proc.kill()
                proc.wait()
            except BaseException:
                proc.kill()
                proc.wait()
                raise
    return {"pid": proc.pid, "exit": proc.returncode, "timeout": timed_out,
            "seconds": round(time.monotonic() - start, 3)}

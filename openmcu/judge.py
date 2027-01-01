"""Check independent bus and UART observations without trusting build labels."""

import re
from collections import Counter
from dataclasses import asdict

from .conversion import (RENODE_CALIBRATION, Calibration, aht_crc, aht_values,
                         bme_stimulus_matches, hs300_stimulus_matches, hs300_values)
from .devices import AHT20, BME280, HS3001, SHT45
from .scenarios import MIN_WAIT_US, physical_values, valid_checksums
from .signals import resolve_signals, sample_memory
from .wiring import check_wiring, update_timing

SAMPLE = re.compile(r"SAMPLE ([A-Fa-f0-9]{8,16}) (CRC_ERROR|BUSY|OK (-?\d{1,7}) (-?\d{1,7}))")
EXPECTED_WRITE = [0x88, 0xFD, 0x89]
BLOCKED = "BLOCKED"
FAIL = "FAIL"
PASS = "PASS"


def parse_uart(text, sensor=SHT45):
    if sensor == AHT20 and re.fullmatch(r"STATUS [A-Fa-f0-9]{2} BUSY", text):
        return {"status": "BUSY", "raw": text[7:9].upper()}
    if text == "BUS_ERROR":
        return {"status": "BUS_ERROR"}
    match = SAMPLE.fullmatch(text)
    if not match:
        return None
    frame, status, temp, rh = match.groups()
    if len(frame) != sensor.frame_bytes * 2 or (status == "BUSY" and sensor not in (AHT20, HS3001)):
        return None
    if temp is None:
        return {"status": status, "raw": frame.upper()}
    return {"status": "OK", "raw": frame.upper(), "temp": int(temp), "rh": int(rh)}


def decode_uart(path):
    if not path.is_file():
        return ""
    raw = path.read_bytes()
    if not raw.endswith(b"\n"):
        return ""
    return raw.decode("ascii", "replace").removesuffix("\n").removesuffix("\r")


def observation(record, sensor):
    if "memory" in record:
        return record.get("observed")
    return parse_uart(record["uart"], sensor)


def assess_output(record, step, delivered, sensor=SHT45, expected=None):
    """Check the target's response only after the stimulus was independently verified."""
    observed = observation(record, sensor)
    if observed is None:
        return BLOCKED, "NO_OBSERVATION", "缺少可判定的串口响应，检查输出格式和启动状态。"
    record["observed"] = observed
    if observed.get("raw") and observed["raw"] != delivered.hex().upper():
        return FAIL, "FRAME_MISMATCH", "串口所报帧与数据寄存器中的帧不一致。"
    if observed["status"] != step.expected_status:
        if step.expected_status == "CRC_ERROR" and observed["status"] == "OK":
            return FAIL, "BAD_CRC_ACCEPTED", "注入的校验错误已到达固件，但固件接受了该帧。"
        if (step.expected_status == "BUSY" and observed["status"] == "OK"
                and sensor == HS3001):
            return FAIL, "BAD_STALE_ACCEPTED", "状态位显示数据已过期，但固件接受了旧读数。"
        return FAIL, "WRONG_STATUS", f"预期 {step.expected_status}，固件返回 {observed['status']}。"
    if observed["status"] == "CRC_ERROR":
        return PASS, "CRC_REJECTED", "已核对损坏的帧，固件拒绝了无效读数。"
    if observed["status"] == "BUS_ERROR":
        return PASS, "BUS_REPORTED", "已核对仿真地址无应答，固件报告了通信错误。"
    if observed["status"] == "BUSY":
        if sensor == HS3001:
            return PASS, "STALE_REJECTED", "状态位显示数据已过期，固件拒绝了旧读数。"
        return PASS, "BUSY_REJECTED", "状态字显示测量未结束，固件报告忙态并丢弃旧值。"

    if expected is None:
        expected = physical_values(delivered)
    if observed["temp"] != expected[0]:
        swapped = delivered[1::-1] + delivered[2:]
        if sensor == SHT45 and observed["temp"] == physical_values(swapped)[0]:
            return FAIL, "BYTE_ORDER", "交换温度高低字节可复算出该错误值，优先检查拼接顺序。"
        if sensor == HS3001:
            swapped = delivered[:2] + bytes(reversed(delivered[2:4])) + delivered[4:]
            if observed["temp"] == hs300_values(swapped)[0]:
                return FAIL, "BYTE_ORDER", "交换温度高低字节可复算出该错误值，优先检查拼接顺序。"
        return FAIL, "TEMPERATURE", "固件温度与原始字节独立换算结果不一致。"
    if observed["rh"] != expected[1]:
        return FAIL, "HUMIDITY", "固件湿度与原始字节独立换算结果不一致。"
    if sensor != SHT45:
        return PASS, "MEASURED", "已核对采样命令、等待时间、原始数据及温湿度换算。"
    if record["wait_us"] < MIN_WAIT_US:
        return FAIL, "EARLY_READ", "一次读取前的等待短于本实验规定的 8.3 ms，当前模型可立即返回数据。"
    return PASS, "MEASURED", "温湿度、校验、命令和固定等待策略均符合样例约定。"


def bus_events(trace):
    tx = [[int(a), int(b), int(clock)] for a, b, clock in
          re.findall(r"i2c1: LAB TX (\d+) (\d+) (\d+)", trace)]
    rx = [[int(i), int(a), int(b)] for i, a, b in
          re.findall(r"i2c1: LAB RX (\d+) (\d+) (\d+)", trace)]
    return tx, rx


def event_order(trace):
    return "".join(re.findall(r"i2c1: LAB ([TR])X \d+ \d+ \d+", trace))


def judge_step(record, step, trace, sensor=SHT45, address=None, calibration=None):
    tx, rx = bus_events(trace)
    record["tx"] = tx
    record["rx"] = rx
    if "memory" in record and not record.get("observed"):
        return BLOCKED, "MEMORY", "内存观测不完整或状态码未知，检查变量映射和采样周期。"
    if not record["uart"] and "memory" not in record:
        return BLOCKED, "NO_OBSERVATION", "串口观察窗口内无输出，不能判定功能是否通过。"
    if not tx:
        return BLOCKED, "NO_BUS", "未观察到 I²C 数据寄存器写入。"
    if (any(value > 255 for _, old, new in rx for value in (old, new))
            or any(value > 255 for old, new, _ in tx for value in (old, new))):
        return BLOCKED, "BAD_TRACE", "寄存器记录中出现超出字节范围的数据。"
    if any(b[2] < a[2] for a, b in zip(tx, tx[1:])):
        return BLOCKED, "BAD_TRACE", "仿真时钟在采样中出现倒退。"
    if sensor != SHT45:
        return judge_peripheral(record, step, trace, sensor, sensor.address(address), calibration)

    sent = [triple[0] for triple in tx]
    received = [triple[1] for triple in tx]
    if step.fault in ("absent", "busy"):
        expected_tx = [0x88] if step.fault == "absent" else EXPECTED_WRITE
        expected_bus = expected_tx[:-1] + [expected_tx[-1] + 2]
        if (sent != expected_tx or received != expected_bus or rx
                or "0x45, but target is not registered" not in trace):
            return BLOCKED, "MISSED_INJECTION", "未证实空地址注入和无应答，无法判定本次恢复。"
        if step.fault == "busy":
            record["wait_us"] = tx[2][2] - tx[1][2]
        return assess_output(record, step, b"")
    if len(sent) < len(EXPECTED_WRITE) and sent == EXPECTED_WRITE[:len(sent)]:
        return BLOCKED, "INCOMPLETE_COMMAND", "写命令记录不全，无法确认本次测量。"
    if sent != EXPECTED_WRITE:
        return FAIL, "COMMAND", "本实验要求一次写入 0xFD 后读取 0x44，实际命令序列有差异。"
    record["wait_us"] = tx[2][2] - tx[1][2]
    if step.fault == "max_delay" and record["wait_us"] < MIN_WAIT_US:
        if (received != [0x88, 0xFD, 0x8B] or rx
                or "0x45, but target is not registered" not in trace):
            return BLOCKED, "MISSED_INJECTION", "未能核实等待窗口内的读地址无应答。"
        observed = observation(record, sensor)
        if observed is None:
            return BLOCKED, "NO_OBSERVATION", "读地址无应答后缺少可判定的串口记录。"
        record["observed"] = observed
        if observed["status"] != "BUS_ERROR":
            return FAIL, "INVALID_AFTER_NACK", "读请求已被拒绝，固件仍返回了其他状态。"
        return FAIL, "EARLY_NACK", "按最慢转换情景模拟，固件提前读取，收到无应答并上报通信错误。"
    if received != sent:
        return BLOCKED, "BAD_TRACE", "本步骤的输出地址或命令被意外改变。"
    if [t[0] for t in rx] != [1, 2, 3, 4, 5, 6]:
        return BLOCKED, "INCOMPLETE_FRAME", "缺少完整的六字节读取记录。"
    if event_order(trace) != "TTTRRRRRR":
        return BLOCKED, "BAD_TRACE", "寄存器读写顺序与本次采样协议不符。"

    original = bytes(row[1] for row in rx)
    delivered = bytes(row[2] for row in rx)
    record["original"] = original.hex().upper()
    record["delivered"] = delivered.hex().upper()
    if step.raw:
        if delivered != bytes.fromhex(step.raw):
            return BLOCKED, "FRAME_NOT_DELIVERED", "实际送达的帧与先前的串口记录不同。"
        return assess_output(record, step, delivered)
    if not valid_checksums(original):
        return BLOCKED, "MODEL_CRC", "模型原始帧的校验与独立计算不符。"
    temp, rh = physical_values(original)
    if (temp, rh) != (round(step.temp * 100), round(step.rh * 100)):
        return BLOCKED, "STIMULUS", "模型返回值与设定输入不吻合，先检查刺激条件。"
    if any((old ^ new) != int(i == step.flipped_byte) for i, old, new in rx):
        return BLOCKED, "MISSED_INJECTION", "实际送入固件的字节与场景要求不一致。"
    return assess_output(record, step, delivered)


def startup_evidence(trace, sensor, address, trim_hex=None):
    """Verify the actual register exchange before trusting a READY announcement."""
    tx, rx = bus_events(trace)
    evidence = {"tx": tx, "rx": rx}
    if (any(old != new or not 0 <= old <= 255 for old, new, _ in tx)
            or any(not 0 <= byte <= 255 for _, old, new in rx for byte in (old, new))
            or any(old != new for i, old, new in rx if i <= 2 or not trim_hex)
            or any(a[2] > b[2] for a, b in zip(tx, tx[1:]))
            or [item[0] for item in rx] != list(range(1, len(rx) + 1))):
        return evidence, "初始化阶段的总线记录异常。"
    w, r = address << 1, (address << 1) | 1
    written = [item[0] for item in tx]
    received = bytes(item[2] for item in rx)
    if sensor == AHT20:
        if (written != [r] or received != b"\x18" or tx[0][2] < 100000
                or event_order(trace) != "TR"):
            return evidence, "需等待上电 100 ms 并读回 AHT20 状态 0x18，当前记录不足。"
        return evidence, None
    if sensor == HS3001:
        # One request-fetch cycle discards the first, invalid measurement.
        if (written != [w, r] or len(received) != 4
                or tx[1][2] - tx[0][2] < sensor.wait_us
                or event_order(trace) != "TTRRRR"):
            return evidence, "需一次测量请求（写事务）、等待至少 35 ms 后读 4 字节丢弃，当前记录不足。"
        return evidence, None
    expected = [w, 0xD0, r, w, 0xE0, 0xB6, w, 0xF3, r, w, 0x88, r, w, 0xE1, r, w, 0xF2, 1]
    order = "TTTR" + "TTT" + "TTTR" + "TTT" + "R" * 26 + "TTT" + "R" * 7 + "TTT"
    if (written != expected or len(received) != 35 or received[:2] != b"\x60\x00"
            or event_order(trace) != order
            or tx[6][2] - tx[5][2] < 2000):
        return evidence, "请核对 BME280 芯片 ID、复位、状态、两段校准数据及湿度过采样配置。"
    if trim_hex and received[2:] != bytes.fromhex(trim_hex):
        return evidence, "实际送达的 BME280 校准参数与串口记录不一致。"
    trim = Calibration.decode(received[2:])
    evidence["calibration"] = asdict(trim)
    if Calibration.decode(bytes(old for _, old, _ in rx[2:])) != RENODE_CALIBRATION:
        return evidence, "读到的温湿度校准参数与当前 Renode 模型约定不一致。"
    return evidence, None


def judge_hs3001(record, step, trace, sensor, address):
    """HS3001: a zero-length write requests the conversion, then one fetch."""
    tx, rx = record["tx"], record["rx"]
    w, r = address << 1, (address << 1) | 1
    sent = [item[0] for item in tx]
    reached = [item[1] for item in tx]
    nack = f"0x{address ^ 1:X}, but target is not registered"
    if step.fault == "absent":
        if (sent != [w] or reached != [w ^ 2] or rx or nack not in trace):
            return BLOCKED, "MISSED_INJECTION", "未证实空地址注入和无应答，无法判定本次恢复。"
        return assess_output(record, step, b"", sensor)
    if sent == [w]:
        return BLOCKED, "INCOMPLETE_COMMAND", "总线命令不完整，检查设备地址及驱动的读取路径。"
    if sent != [w, r]:
        return FAIL, "COMMAND", f"本例约定 {sensor.part} 采样命令 {sensor.command}，请核对实际写入序列。"
    if step.fault == "busy":
        if (reached != [w, r ^ 2] or rx or nack not in trace):
            return BLOCKED, "MISSED_INJECTION", "未证实读地址无应答，无法判定本次恢复。"
        record["wait_us"] = tx[1][2] - tx[0][2]
        return assess_output(record, step, b"", sensor)
    if reached != sent:
        return BLOCKED, "BAD_TRACE", "采样命令被意外改变。"
    if [item[0] for item in rx] != list(range(1, sensor.frame_bytes + 1)):
        return BLOCKED, "INCOMPLETE_FRAME", f"读取记录应含 {sensor.frame_bytes} 个连续字节。"
    if event_order(trace) != "TTRRRR":
        return BLOCKED, "BAD_TRACE", "寄存器读写顺序与本次采样协议不符。"
    original = bytes(row[1] for row in rx)
    delivered = bytes(row[2] for row in rx)
    record["original"] = original.hex().upper()
    record["delivered"] = delivered.hex().upper()
    if step.raw:
        if delivered != bytes.fromhex(step.raw):
            return BLOCKED, "FRAME_NOT_DELIVERED", "实际送达的帧与先前的串口记录不同。"
    elif any(old != new for _, old, new in rx):
        return BLOCKED, "MISSED_INJECTION", "实际送入固件的字节与场景要求不一致。"
    record["wait_us"] = tx[1][2] - tx[0][2]
    if record["wait_us"] < sensor.wait_us:
        decoded = observation(record, sensor)
        if not decoded:
            return BLOCKED, "NO_OBSERVATION", "提前请求后未获得可判定的串口记录。"
        record["observed"] = decoded
        return FAIL, "EARLY_READ", f"固定等待不足，当前 {sensor.part} 场景要求至少 {sensor.wait_us / 1000:g} ms。"
    if step.raw:
        values = (round(step.temp * 100), round(step.rh * 100))
    else:
        if not hs300_stimulus_matches(step, original):
            return BLOCKED, "STIMULUS", "HS3001 原始帧与设定刺激不符，先检查刺激条件。"
        values = hs300_values(original)
    if step.expected_status == "OK":
        record["reference"] = dict(temp=values[0], rh=values[1])
    return assess_output(record, step, delivered, sensor, values)


def judge_peripheral(record, step, trace, sensor, address, calibration):
    if sensor == HS3001:
        return judge_hs3001(record, step, trace, sensor, sensor.address(address))
    tx, rx = record["tx"], record["rx"]
    w, r = address << 1, (address << 1) | 1
    command = [w, 0xAC, 0x33, 0, r] if sensor == AHT20 else [w, 0xF4, 0x25, w, 0xF7, r]
    sent = [item[0] for item in tx]
    reached = [item[1] for item in tx]
    probed = sensor == AHT20 and sent == command + [r]
    if probed:
        command.append(r)
    expected = [w] if step.fault == "absent" else command
    if sent != expected:
        if len(sent) < len(expected) and sent == expected[:len(sent)]:
            return BLOCKED, "INCOMPLETE_COMMAND", "总线命令不完整，检查设备地址及驱动的读取路径。"
        return FAIL, "COMMAND", f"本例约定 {sensor.part} 采样命令 {sensor.command}，请核对实际写入序列。"
    if step.fault != "absent":
        trigger = 3 if sensor == AHT20 else 2
        record["wait_us"] = tx[trigger + 1][2] - tx[trigger][2]
    if step.fault in ("absent", "busy"):
        nack = f"0x{address ^ 1:X}, but target is not registered"
        if (reached != expected[:-1] + [expected[-1] ^ 2] or rx or nack not in trace):
            return BLOCKED, "MISSED_INJECTION", "未证实空地址注入和无应答，无法判定本次恢复。"
        if sensor == BME280 and step.fault == "busy" and "LAB MODEL release BME280" not in trace:
            return BLOCKED, "MODEL_STATE", "缺少读地址无应答后的模型指针清理记录。"
        return assess_output(record, step, b"", sensor)
    if sent != reached:
        return BLOCKED, "BAD_TRACE", "采样命令被意外改变。"
    if sensor == AHT20 and step.fault == "sensor_busy" and len(rx) == 1 and not probed:
        if rx != [[1, 0x98, 0x98]]:
            return BLOCKED, "MODEL_STATE", "AHT20 独立状态读取未返回预期的忙状态。"
        if record["wait_us"] < sensor.wait_us:
            return FAIL, "EARLY_READ", "本例要求先等待 80 ms，再检查状态。"
        record["delivered"] = record["original"] = "98"
        record["status_probe"] = "98"
        return assess_output(record, step, b"\x98", sensor)
    if [t[0] for t in rx] != list(range(1, sensor.frame_bytes + 1 + int(probed))):
        return BLOCKED, "INCOMPLETE_FRAME", f"读取记录应含 {sensor.frame_bytes} 个连续字节。"
    order = ("TTTTTRT" if probed else "T" * len(command)) + "R" * sensor.frame_bytes
    if event_order(trace) != order:
        return BLOCKED, "BAD_TRACE", "寄存器读写顺序与本次采样协议不符。"
    if probed:
        status = bytes.fromhex(step.raw)[0] if step.raw else 0x18
        if rx[0] != [1, 0x18, status]:
            return BLOCKED, "MODEL_STATE", "缺少先读一字节就绪状态、再读完整帧的证据。"
        record["status_probe"] = f"{status:02X}"
        rx = rx[1:]
    original = bytes(row[1] for row in rx)
    delivered = bytes(row[2] for row in rx)
    record["original"] = original.hex().upper()
    record["delivered"] = delivered.hex().upper()
    if step.raw:
        if delivered != bytes.fromhex(step.raw):
            return BLOCKED, "FRAME_NOT_DELIVERED", "实际送达的帧与先前的串口记录不同。"
    elif any((old ^ new) != int(i - int(probed) == step.flipped_byte) for i, old, new in rx):
        return BLOCKED, "MISSED_INJECTION", "实际送入固件的字节与场景要求不一致。"
    if record["wait_us"] < sensor.wait_us:
        decoded = observation(record, sensor)
        if not decoded:
            return BLOCKED, "NO_OBSERVATION", "提前请求后未获得可判定的串口记录。"
        record["observed"] = decoded
        return FAIL, "EARLY_READ", f"固定等待不足，当前 {sensor.part} 场景要求至少 {sensor.wait_us / 1000:g} ms。"
    if step.raw:
        values = (round(step.temp * 100), round(step.rh * 100))
    elif sensor == AHT20:
        if not aht_crc(original):
            return BLOCKED, "MODEL_CRC", "AHT20 模型的原始帧校验不符。"
        if original[0] != (0x98 if step.fault == "sensor_busy" else 0x18):
            return BLOCKED, "MODEL_STATE", "AHT20 忙态与场景不一致。"
        values = aht_values(original)
        if step.fault != "sensor_busy" and values != (round(step.temp * 100), round(step.rh * 100)):
            return BLOCKED, "STIMULUS", "原始帧反算的环境值与输入不符。"
    else:
        if not calibration or not bme_stimulus_matches(step, original):
            return BLOCKED, "STIMULUS", "BME280 原始帧或校准数据缺失，或原始值与设定不符。"
        values = calibration.values(original)
    if step.expected_status == "OK":
        record["reference"] = dict(temp=values[0], rh=values[1])
    return assess_output(record, step, delivered, sensor, values)


def memory_output(row, trace, number, fields, signals, previous):
    values = sample_memory(trace, number, fields)
    row["memory"] = values
    if values is None or previous is None:
        return values, "缺少相邻的完整内存观测，无法将样本与总线事务对应。"
    modulus = 1 << (fields["sequence"]["bytes"] * 8)
    if values["sequence"] != (previous["sequence"] + 1) % modulus:
        return values, "样本计数器没有恰好前进一次。请检查周期或采样完成标志。"
    marker = trace.find("cpu: LAB MEM")
    if marker < 0 or "i2c1: LAB " in trace[marker:]:
        return values, "内存读取和总线事务先后顺序不符。"
    status = next((name for name, value in signals["codes"].items() if value == values["status"]), None)
    if not status:
        return values, "状态变量与配置的返回码不匹配。"
    row["observed"] = {"status": status}
    if status == "OK":
        row["observed"].update(temp=values["temp"], rh=values["rh"])
    return values, None


def inspect_run(directory, steps, process, sensor=SHT45, address=None, signals=None, audit=False,
                clock_mhz=8, mcu_profile=None):
    log = (directory / "renode.log").read_text(encoding="utf-8", errors="replace")
    chunks = re.split(r"Script: LAB CASE (\d+)\b", log)
    labels = [int(n) for n in chunks[1::2]]
    boot = decode_uart(directory / "boot.uart")
    fields = initial = previous = None
    if signals:
        fields = resolve_signals(directory / "firmware.elf", signals)
        initial = previous = sample_memory(chunks[0], 0, fields)
        boot = "SRAM" if initial else ""
    valid_order = labels == list(range(1, len(steps) + 1))
    problem = None
    problem_code = "SIMULATION"
    if process["timeout"] or process["exit"] != 0:
        problem = "仿真器超时或退出异常。"
    elif ("[ERROR]" in log or "[FATAL]" in log or log.count("Script: LAB FINISHED") != 1
          or "non existing peripheral" in log or "Script: LAB FINISHED" not in chunks[-1]):
        problem = "仿真器报错、外设未建模或缺少完整的结束记录。"
    elif not valid_order:
        problem = "实验步骤缺失、重复或次序不一致。"
    elif audit and chunks[0].count("Script: LAB AUDIT 1") != 1:
        problem_code = "SETUP_EVIDENCE"
        problem = "缺少启动期间的外设配置观察记录。"
    elif signals and not initial:
        problem_code = "MEMORY"
        problem = "启动窗口结束时缺少内存观测，请核对 ELF 变量和启动时长。"
    elif not signals and boot != "READY" and mcu_profile is not None:
        found4 = re.findall(r"i2c1: LAB GPIO (\d+) (\d+) (\d+) (\d+) (\d+) (\d+) (\d+)", chunks[0])
        cfgr4 = int(found4[0][4]) if found4 else None
        if cfgr4 is not None and cfgr4 & 0x3:
            problem_code = "CLOCK_PROFILE"
            problem = f"F4 启动未完成且 CFGR={cfgr4:#x} 未保持 16 MHz HSI 时钟源（SW 非 0）。"
        else:
            problem_code = "BOOT"
            problem = "启动窗口内未收到 READY，先检查串口及固件入口。"
    elif not signals and boot != "READY":
        found_gpio = re.findall(r"i2c1: LAB GPIO (\d+) (\d+) (\d+) (\d+) (\d+) (\d+)", chunks[0])
        cfgr = int(found_gpio[0][3]) if found_gpio else None
        wrong_tree = (clock_mhz == 72 and cfgr is not None and cfgr & 0x3f3fff != 0x1d040a) or (
            clock_mhz == 8 and cfgr is not None and bool(cfgr & 0x7ff))
        if wrong_tree:
            problem_code = "CLOCK_PROFILE"
            problem = (f"固件在首次 I²C 访问后仍未正常上报 READY，且 CFGR={cfgr:#x} 与所选 {clock_mhz} MHz "
                       "时钟配置不符；请确认固件晶振/PLL 配置与所选 clock 一致。")
        else:
            # Keep this generic BOOT wording stable: stored evidence is compared verbatim by check_run.
            problem_code = "BOOT"
            problem = "启动窗口内未收到 READY，先检查串口及固件入口。"

    startup = calibration = None
    if sensor != SHT45:
        startup, issue = startup_evidence(chunks[0], sensor, sensor.address(address), steps[0].trim)
        if "calibration" in startup:
            calibration = Calibration(**startup["calibration"])
        if re.search(r"i2c1\.bme280: Trying to write", log):
            issue = "BME280 模型忽略了部分写入，需检查总线事务的结束条件。"
        if issue and not problem:
            problem = issue
            problem_code = "INITIALIZATION"
    timing = {}
    if audit:
        update_timing(chunks[0], timing)
    rows = []
    for index, step in enumerate(steps, 1):
        row = dict(index=index, **step.record(), expected=step.expected_status,
                   uart=decode_uart(directory / f"{index:02}.uart"))
        status, code, message = BLOCKED, problem_code, problem
        if valid_order:
            trace = chunks[index * 2]
            memory_error = None
            if signals:
                previous, memory_error = memory_output(row, trace, index, fields, signals, previous)
            decision = judge_step(row, step, trace, sensor, address, calibration)
            setup_issue = None
            if audit and mcu_profile is not None:
                row["wiring"], setup_issue = check_wiring(trace, timing, mcu_profile["pclk1_mhz"],
                                                         profile=mcu_profile)
            elif audit:
                row["wiring"], setup_issue = check_wiring(trace, timing, 36 if clock_mhz == 72 else 8)
            if not problem and memory_error:
                status, code, message = BLOCKED, "MEMORY", memory_error
            elif not problem and setup_issue and decision[0] != BLOCKED:
                status, code, message = setup_issue
            elif not problem:
                status, code, message = decision
        row.update(verdict=status, code=code, message=message)
        rows.append(row)

    # Check every step in a fault burst before claiming that recovery succeeded.
    burst = []
    for row in rows:
        if row["expected"] != "OK":
            burst.append(row["verdict"])
        elif burst:
            row["recovery"] = all(state == PASS for state in burst) and row["verdict"] == PASS
            burst.clear()
    counts = Counter(item["verdict"] for item in rows)
    verdict = BLOCKED if counts[BLOCKED] else FAIL if counts[FAIL] else PASS
    trace_codes = Counter(item["code"] for item in rows)
    hints = []
    temperatures = [row for row in rows if row.get("observed", {}).get("status") == "OK"
                    and row["expected"] == "OK"]
    if len({r["temp"] for r in temperatures}) >= 3 and len(
            {r["observed"]["temp"] for r in temperatures}) == 1:
        hints.append("至少三个不同的温度输入得到了相同读数。请检查常量、缓存和采样更新。")
    if trace_codes["BYTE_ORDER"] >= 2:
        hints.append("多个样本符合高低字节倒置的计算结果。检查温度寄存器拼接，保留原始帧校验顺序。")
    if trace_codes["EARLY_READ"] or trace_codes["EARLY_NACK"]:
        hints.append("固定等待不足。该检查以仿真时钟为准，真实总线时序需上板确认。")
    if trace_codes["BAD_CRC_ACCEPTED"]:
        hints.append("先校验 AHT20 状态与数据的整帧 CRC。" if sensor == AHT20
                     else "确认温度与湿度各自的 CRC 均通过后再发布读数。")
    warnings = sorted(set(re.findall(r"\[WARNING\] (.+)", log)))
    result = {"verdict": verdict, "boot": boot, "counts": dict(counts), "codes": dict(trace_codes),
              "hints": hints, "rows": rows, "warnings": warnings}
    if startup is not None:
        result["startup"] = startup
    if signals:
        result["signals"] = {"fields": fields, "initial": initial}
    return result

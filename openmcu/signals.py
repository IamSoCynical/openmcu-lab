"""Observe periodic firmware through its own SRAM variables. No target instrumentation."""

import json
import re
import struct
from pathlib import Path

from .build import check_elf


FIELDS = ("sequence", "status", "temp", "rh")
SYMBOL = re.compile(r"[A-Za-z_][A-Za-z_0-9]{0,99}", re.ASCII)


def parse_signals(data):
    if not isinstance(data, dict) or set(data) != {*FIELDS, "boot_ms", "period_ms", "codes"}:
        raise ValueError("Provide sequence, status, temp, rh, codes, boot_ms and period_ms")
    for key in FIELDS:
        if not isinstance(data[key], str) or not SYMBOL.fullmatch(data[key]):
            raise ValueError(f"{key} must name a C integer global")
    if len({data[key] for key in FIELDS}) != len(FIELDS):
        raise ValueError("Use four different observation variables")
    for key in ("boot_ms", "period_ms"):
        if type(data[key]) is not int or not 1 <= data[key] <= 2000:
            raise ValueError(f"{key} must be 1–2000 ms")
    codes = data["codes"]
    if (not isinstance(codes, dict) or "OK" not in codes
            or set(codes) - {"OK", "CRC_ERROR", "BUS_ERROR", "BUSY"}
            or any(type(value) is not int or not 0 <= value <= 0xffffffff for value in codes.values())
            or len(set(codes.values())) != len(codes)):
        raise ValueError("Map each observed status to a different unsigned integer")
    return data


def read_signals(path):
    return parse_signals(json.loads(Path(path).read_text(encoding="utf-8-sig")))


def objects(path):
    """Read ELF32 symbol tables. Only unambiguous integer objects in board SRAM qualify."""
    check_elf(path)
    elf = Path(path).read_bytes()
    offset = struct.unpack_from("<I", elf, 32)[0]
    stride, count = struct.unpack_from("<HH", elf, 46)
    if not count or stride != 40 or offset + count * stride > len(elf):
        raise ValueError("A symbol-bearing ELF is required for memory observation")
    sections = [struct.unpack_from("<10I", elf, offset + i*stride) for i in range(count)]
    result = {}

    def content(section):
        start, length = section[4:6]
        if start + length > len(elf):
            raise ValueError("Truncated ELF symbol or string table")
        return elf[start:start+length]

    for section in sections:
        if section[1] != 2:
            continue
        if section[9] != 16 or section[6] >= count or sections[section[6]][1] != 3 or section[5] % 16:
            raise ValueError("Invalid ELF symbol table")
        strings = content(sections[section[6]])
        for index, value, size, info, _, shndx in struct.iter_unpack("<IIIBBH", content(section)):
            if (info & 15 != 1 or size not in (1, 2, 4) or not 0 < shndx < count
                    or value % size or not 0x20000000 <= value <= 0x20005000 - size):
                continue
            section_data = sections[shndx]
            if (section_data[2] & 3 != 3 or not section_data[3] <= value
                    or value + size > section_data[3] + section_data[5]):
                continue
            end = strings.find(b"\0", index, index + 101)
            if end <= index:
                continue
            name = strings[index:end].decode("ascii", "replace")
            if not SYMBOL.fullmatch(name):
                continue
            result[name] = ({"address": value, "bytes": size} if name not in result else None)
    return {name: item for name, item in result.items() if item is not None}


def resolve_signals(path, mapping):
    parse_signals(mapping)
    table = objects(path)
    fields = {}
    seen = set()
    for key in FIELDS:
        name = mapping[key]
        if name not in table:
            raise ValueError(f"Missing, ambiguous or unsupported SRAM object {name}")
        item = table[name]
        locations = set(range(item["address"], item["address"] + item["bytes"]))
        if seen & locations:
            raise ValueError("Overlapping observation variables")
        if key in ("temp", "rh") and item["bytes"] < 2:
            raise ValueError("Use 16 or 32 bits for centi-units")
        seen.update(locations)
        fields[key] = {"name": name, **item}
    if max(mapping["codes"].values()) >= 1 << (fields["status"]["bytes"] * 8):
        raise ValueError("A status code exceeds the variable width")
    return fields


def observe_window(index, mapping):
    """Only validated ASCII identifiers reach the monitor. Firmware is never written."""
    ms = mapping["boot_ms"] if index == 0 else mapping["period_ms"]
    commands = [f'emulation RunFor "{ms // 1000}.{ms % 1000:03d}"',
                'python """', "bus = monitor.Machine.SystemBus", "cpu = monitor.Machine['sysbus.cpu']"]
    for key in FIELDS:
        commands.extend([
            f"address = bus.GetSymbolAddress('{mapping[key]}')",
            "word = int(bus.ReadDoubleWord(address & 0xFFFFFFFC))",
            f"cpu.InfoLog('LAB MEM {index} {key} {{0}} {{1}}', int(address), word)",
        ])
    commands.append('"""')
    return commands


def sample_memory(trace, number, fields):
    readings = re.findall(r"cpu: LAB MEM (\d+) (\w+) (\d+) (\d+)", trace)
    if [(int(n), key) for n,key,_,_ in readings] != [(number,k) for k in FIELDS]:
        return None
    result = {}
    words = {}
    for _, key, raw_address, raw_word in readings:
        spec = fields[key]
        address = int(raw_address)
        word = int(raw_word)
        if address != spec["address"] or not 0 <= word <= 0xffffffff:
            return None
        if words.setdefault(address & ~3, word) != word:
            return None
        bits = spec["bytes"] * 8
        value = (word >> (8 * (address % 4))) & ((1 << bits) - 1)
        if key == "temp" and value & (1 << (bits - 1)):
            value -= 1 << bits
        result[key] = value
    return result

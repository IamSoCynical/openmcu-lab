"""STM32F4 profile spike: reuse upstream .repl/mappings, total-bus hooks and the judge.

Run from the project root:
    python -m openmcu.f4_spike --output runs/f4-spike

Only isolated copies of firmware sources are adapted. The STM32F103 default build,
lab.py CLI and judge.py F1 rules are untouched. Zero new C# peripheral models are used.
"""

import argparse
import difflib
import json
import os
import re
import shutil
import subprocess
import time
from pathlib import Path

from .build import MUTATIONS, NO_WINDOW, find_gcc, find_renode, sha, version
from .devices import SHT45
from .emulator import INSPECT_I2C, script
from .judge import inspect_run
from .profiles import linker_script, profile
from .scenarios import ROOT, Step
from .wiring import check_wiring, update_timing

STEPS = [
    Step("t20", 20, 50, "none"),
    Step("t40", 40, 60, "none"),
    Step("temp_crc", 25, 50, "temp_crc"),
    Step("absent", 25, 50, "absent"),
    Step("busy", 25, 50, "busy"),
    Step("max_delay", 30, 55, "max_delay"),
]

VARIANTS = ("good", "swapped", "skip_crc", "early", "divider", "push_pull")
FIRMWARE_COPY = ("startup.c", "board.c", "main.c", "memory.c", "board.h", "sensor.h",
                 "sht45_adapter.c", "sht45.c", "sht45.h")

# (old, new) pairs applied only to the isolated copy of firmware/board.c.
F4_BOARD_EDITS = [
    ("#define RCC_APB2ENR REG32(0x40021018)\n#define RCC_APB1ENR REG32(0x4002101C)\n"
     "#define GPIOA_CRH   REG32(0x40010804)\n#define GPIOB_CRL   REG32(0x40010C00)",
     "#define RCC_AHB1ENR REG32(0x40023830)\n#define RCC_APB1ENR REG32(0x40023840)\n"
     "#define RCC_APB2ENR REG32(0x40023844)\n#define GPIOA_MODER REG32(0x40020000)\n"
     "#define GPIOA_AFRH  REG32(0x40020020)\n#define GPIOB_MODER REG32(0x40020400)\n"
     "#define GPIOB_OTYPER REG32(0x40020404)\n#define GPIOB_AFRL  REG32(0x40020420)"),
    ("#define USART_SR    REG32(0x40013800)\n#define USART_DR    REG32(0x40013804)\n"
     "#define USART_BRR   REG32(0x40013808)\n#define USART_CR1   REG32(0x4001380C)",
     "#define USART_SR    REG32(0x40011000)\n#define USART_DR    REG32(0x40011004)\n"
     "#define USART_BRR   REG32(0x40011008)\n#define USART_CR1   REG32(0x4001100C)"),
    ("SYSTICK_RVR = ms * 8000u - 1u;", "SYSTICK_RVR = ms * 16000u - 1u;"),
    ("    RCC_APB2ENR |= (1u << 14) | (1u << 3) | (1u << 2) | 1u;\n"
     "    RCC_APB1ENR |= 1u << 21;\n"
     "    (void)RCC_APB1ENR;\n"
     "    GPIOA_CRH = (GPIOA_CRH & ~0xFF0u) | 0x4B0u;\n"
     "    GPIOB_CRL = (GPIOB_CRL & 0x00FFFFFFu) | 0xFF000000u;\n"
     "#ifdef LAB_PLL72\n"
     "    USART_BRR = 625u;\n"
     "#else\n"
     "    USART_BRR = 69u;  // 115200 baud\n"
     "#endif",
     "    RCC_AHB1ENR |= (1u << 1) | (1u << 0);\n"
     "    RCC_APB1ENR |= 1u << 21;\n"
     "    RCC_APB2ENR |= 1u << 4;\n"
     "    (void)RCC_APB1ENR;\n"
     "    GPIOA_MODER = (GPIOA_MODER & ~0x000C0000u) | 0x00080000u;  /* PA9 AF */\n"
     "    GPIOA_MODER = (GPIOA_MODER & ~0x00300000u) | 0x00200000u;  /* PA10 AF */\n"
     "    GPIOA_AFRH = (GPIOA_AFRH & ~0x000000F0u) | 0x00000070u;    /* AF7 */\n"
     "    GPIOA_AFRH = (GPIOA_AFRH & ~0x00000F00u) | 0x00000700u;\n"
     "    GPIOB_MODER = (GPIOB_MODER & ~0x0000F000u) | 0x0000A000u;  /* PB6/PB7 AF */\n"
     "    GPIOB_OTYPER |= 0xC0u;                                    /* open-drain */\n"
     "    GPIOB_AFRL = (GPIOB_AFRL & ~0xFF000000u) | 0x44000000u;    /* AF4 */\n"
     "    USART_BRR = 139u;  /* 16 MHz / 115200 */"),
    ("I2C_CR2 = 8u;", "I2C_CR2 = 16u;"),
    ("I2C_CCR = 40u;", "I2C_CCR = 80u;"),
    ("I2C_TRISE = 9u;", "I2C_TRISE = 17u;"),
]

F4_INSPECT = """
if offset in (0x4, 0x1C, 0x20):
    self.InfoLog('LAB CFG {0} {1}', int(offset), int(value))
if offset == 0x10 and not globals().get('sampled', False):
    sampled = True
    r = lambda address: int(machine.SystemBus.ReadDoubleWord(address))
    self.InfoLog('LAB GPIO {0} {1} {2} {3} {4} {5} {6}', r(0x40023830), r(0x40023840), r(0x40020400), r(0x40020420), r(0x40023808), int(self.ReadDoubleWord(0)), int(self.ReadDoubleWord(4)))
""".strip()

# Renode's STM32_GPIOPort leaves OTYPER writes unhandled, so capture them on the bus.
OTYPER_HOOK = '''$write_ot = """
if offset == 4:
    self.InfoLog('LAB OTYPER {0}', int(value))
"""
sysbus SetHookBeforePeripheralWrite sysbus.gpioPortB $write_ot'''


def port_board(original, variant):
    """Adapt the isolated board.c text for F4 and apply optional board-level defects."""
    text = original
    for old, new in F4_BOARD_EDITS:
        if text.count(old) != 1:
            raise ValueError("board.c F4 edit site changed; refusing an ambiguous port")
        text = text.replace(old, new)
    if variant == "divider":
        if text.count("I2C_CCR = 80u;") != 1:
            raise ValueError("Unexpected CCR site for divider control")
        text = text.replace("I2C_CCR = 80u;", "I2C_CCR = 160u;")
    elif variant == "push_pull":
        text = text.replace("GPIOB_OTYPER |= 0xC0u;", "GPIOB_OTYPER &= ~0xC0u;")
    return text


def spike_script(steps=STEPS, prof=None):
    """Start from the stock SHT45 script; swap only inspect addresses and MIPS rate."""
    prof = prof or profile("stm32f407-spike")
    resc = script(steps, SHT45)
    assert INSPECT_I2C.strip() in resc
    resc = resc.replace(INSPECT_I2C.strip(), F4_INSPECT)
    resc = resc.replace('log "LAB AUDIT 1"', 'log "LAB AUDIT 1"\n' + OTYPER_HOOK, 1)
    resc = resc.replace("sysbus.cpu PerformanceInMips 8",
                        f"sysbus.cpu PerformanceInMips {prof['mips']}")
    # The bus fault-injection hooks (absent/busy/max_delay/CRC) come from emulator.py unchanged.
    for marker in ("$write_absent", "$write_busy", "$write_max_delay"):
        if marker not in resc:
            raise AssertionError(f"Missing stock fault hook {marker}")
    return resc


def build_variant(base, variant, gcc, prof):
    src = base / "src"
    src.mkdir(parents=True)
    for name in FIRMWARE_COPY:
        shutil.copyfile(ROOT / "firmware" / name, src / name)
    original_board = (src / "board.c").read_text(encoding="utf-8")
    (src / "board.c").write_text(port_board(original_board, variant), encoding="utf-8")
    if variant in MUTATIONS and MUTATIONS[variant] is not None:
        filename, before, after = MUTATIONS[variant]
        target = src / filename
        text = target.read_text(encoding="utf-8")
        if text.count(before) != 1:
            raise ValueError(f"Unexpected mutation site for {variant}")
        target.write_text(text.replace(before, after), encoding="utf-8")
    ld_text = linker_script(prof)
    (src / "stm32f4.ld").write_text(ld_text, encoding="utf-8")
    cmd = [
        str(gcc), f"-mcpu={prof['cpu']}", "-mthumb", "-std=gnu11", "-Os",
        "-ffreestanding", "-fno-builtin", "-Wall", "-Wextra", "-Werror",
        "-ffunction-sections", "-fdata-sections", "-nostdlib", "-Wl,--gc-sections",
        "-T", "src/stm32f4.ld", "src/startup.c", "src/board.c", "src/main.c",
        "src/memory.c", "src/sht45_adapter.c", "src/sht45.c", "-lgcc", "-o", "firmware.elf",
    ]
    proc = subprocess.run(cmd, cwd=base, capture_output=True, text=True, timeout=90,
                          creationflags=NO_WINDOW)
    (base / "build.log").write_text(" ".join(cmd) + "\n" + proc.stdout + proc.stderr,
                                    encoding="utf-8")
    if proc.returncode:
        raise RuntimeError(f"F4 build failed for {variant}: {proc.stderr[-800:]}")
    return base / "firmware.elf"


def simulate_variant(sim, elf, prof, renode):
    sim.mkdir(parents=True)
    shutil.copyfile(elf, sim / "firmware.elf")
    shutil.copyfile(ROOT / "platform" / prof["repl"], sim / "lab.repl")
    (sim / "lab.resc").write_text(spike_script(prof=prof), encoding="ascii")
    (sim / "config.ini").write_text(
        "[general]\ncollapse-repeated-log-entries = False\n"
        f"history-path = {(sim / 'history').resolve().as_posix()}\n"
        "[monitor]\nbreak-script-on-exception = True\n", encoding="utf-8")
    command = [str(renode), "--plain", "--disable-gui", "--port", "-1",
               "--config", str((sim / "config.ini").resolve()),
               "-e", "include @lab.resc", "-e", "quit"]
    start = time.monotonic()
    timed_out = False
    env = dict(os.environ, DOTNET_CLI_TELEMETRY_OPTOUT="1", OMP_NUM_THREADS="1")
    with (sim / "renode.log").open("wb") as out:
        proc = subprocess.Popen(command, cwd=sim, stdin=subprocess.DEVNULL,
                                stdout=out, stderr=subprocess.STDOUT, env=env,
                                creationflags=NO_WINDOW)
        try:
            proc.wait(timeout=120)
        except subprocess.TimeoutExpired:
            timed_out = True
            proc.kill()
            proc.wait()
    return {"exit": proc.returncode, "timeout": timed_out,
            "seconds": round(time.monotonic() - start, 2)}


def evaluate(variant, functional, wiring_rows):
    codes = [row["code"] for row in functional["rows"]]
    w_codes = [w["code"] for w in wiring_rows]
    fv = functional["verdict"]
    if variant == "good":
        ok = fv == "PASS" and all(w["status"] == "PASS" for w in wiring_rows)
        expect = "功能 PASS，且全部配置快照通过 F4 板级检查"
    elif variant == "swapped":
        ok = fv == "FAIL" and codes.count("BYTE_ORDER") >= 2
        expect = "检出 BYTE_ORDER（高低字节反序）"
    elif variant == "skip_crc":
        ok = fv == "FAIL" and "BAD_CRC_ACCEPTED" in codes
        expect = "检出 BAD_CRC_ACCEPTED（坏 CRC 被接受）"
    elif variant == "early":
        ok = fv == "FAIL" and ("EARLY_READ" in codes or "EARLY_NACK" in codes)
        expect = "检出提前读取（EARLY_READ / EARLY_NACK）"
    elif variant == "divider":
        ok = fv == "PASS" and all(c == "I2C_CCR" for c in w_codes)
        expect = "功能层仍 PASS（模拟器忽略 CCR 分频），F4 板级检查全项报 I2C_CCR"
    elif variant == "push_pull":
        ok = fv == "PASS" and all(c == "PIN_MODE" for c in w_codes)
        expect = "功能层仍 PASS（模拟器不模拟电气开漏），F4 板级检查全项报 PIN_MODE"
    else:
        raise ValueError(variant)
    return ok, expect


def run_spike(output):
    prof = profile("stm32f407-spike")
    gcc, renode = find_gcc(), find_renode()
    renode_version = version(renode)
    output.mkdir(parents=True, exist_ok=True)
    results = {}
    diff_lines = [0, 0]
    for variant in VARIANTS:
        vdir = output / variant
        if vdir.exists():
            shutil.rmtree(vdir)
        elf = build_variant(vdir, variant, gcc, prof)
        sim = vdir / "sim"
        proc = simulate_variant(sim, elf, prof, renode)
        functional = inspect_run(sim, STEPS, proc, SHT45, audit=False)
        log = (sim / "renode.log").read_text(encoding="utf-8", errors="replace")
        chunks = re.split(r"Script: LAB CASE (\d+)\b", log)
        timing = {}
        update_timing(chunks[0], timing)
        wiring_rows = []
        for index in range(1, len(STEPS) + 1):
            _, issue = check_wiring(chunks[index * 2], timing, prof["pclk1_mhz"], profile=prof)
            wiring_rows.append({"status": issue[0] if issue else "PASS",
                                "code": issue[1] if issue else "OK"})
        ok, expect = evaluate(variant, functional, wiring_rows)
        results[variant] = {
            "met_expectation": ok,
            "expect": expect,
            "functional_verdict": functional["verdict"],
            "codes": [row["code"] for row in functional["rows"]],
            "wiring_codes": [w["code"] for w in wiring_rows],
            "elf_sha256": sha(elf),
            "seconds": proc["seconds"],
            "timeout": proc["timeout"],
        }
        print(f"{variant}: met={ok} functional={functional['verdict']} "
              f"wiring={sorted(set(w['code'] for w in wiring_rows))} ({proc['seconds']}s)", flush=True)
        if variant == "good":
            good_board = (vdir / "src" / "board.c").read_text(encoding="utf-8")
            diff_text = "".join(difflib.unified_diff(
                (ROOT / "firmware" / "board.c").read_text(encoding="utf-8").splitlines(True),
                good_board.splitlines(True), fromfile="a/firmware/board.c",
                tofile="b/f4/board.c"))
            diff_lines = [sum(1 for l in diff_text.splitlines() if l.startswith("+") and not l.startswith("+++")),
                          sum(1 for l in diff_text.splitlines() if l.startswith("-") and not l.startswith("---"))]
            (output / "board-f4.patch").write_text(diff_text, encoding="utf-8")
            (output / "stm32f4.ld").write_text(linker_script(prof), encoding="utf-8")
    repl_text = (ROOT / "platform" / prof["repl"]).read_text(encoding="utf-8")
    summary = {
        "scope": "STM32F4 profile spike only; lab.py default F103 chain unchanged; no C# peripheral model added",
        "renode_version": renode_version,
        "profile": prof["key"],
        "clock_mhz": prof["pclk1_mhz"],
        "steps": [s.record() for s in STEPS],
        "metrics": {
            "board_c_added_lines": diff_lines[0],
            "board_c_removed_lines": diff_lines[1],
            "linker_script_lines": len(linker_script(prof).splitlines()),
            "repl_lines": len(repl_text.splitlines()),
            "new_csharp_models": 0,
        },
        "all_met": all(item["met_expectation"] for item in results.values()),
        "variants": results,
    }
    (output / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n",
                                         encoding="utf-8")
    lines = [
        "# STM32F4 profile spike 结果",
        "",
        f"- Renode：{renode_version}；板级配置：`{prof['key']}`（16 MHz HSI，I²C1 100 kHz，SHT45）",
        f"- 指标：`board.c` 移植副本 diff +{diff_lines[0]}/-{diff_lines[1]} 行；"
        f"链接脚本 {summary['metrics']['linker_script_lines']} 行；本地最小 `.repl` {summary['metrics']['repl_lines']} 行；"
        "新增 C# 外设模型 0 个。",
        "- 判定复用：总线故障注入钩子与 `judge.inspect_run` 功能判定逻辑未改；板级检查走 `wiring.check_wiring(..., profile=...)`。",
        f"- 总体预期符合：**{summary['all_met']}**（注：6 组对照各有预期，功能 PASS 不等于驱动质量通过）。",
        "",
        "| 对照版本 | 符合预期 | 功能判定 | 功能代码 | 板级检查代码 |",
        "|---|---|---|---|---|",
    ]
    for name, item in results.items():
        lines.append(f"| `{name}` | {item['met_expectation']} | {item['functional_verdict']} | "
                     f"{', '.join(sorted(set(item['codes'])))} | {', '.join(sorted(set(item['wiring_codes'])))} |")
    (output / "report.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"Summary: {output / 'summary.json'} · all_met={summary['all_met']}")
    return summary


def main(argv=None):
    parser = argparse.ArgumentParser(description="Run the isolated STM32F4 profile spike")
    parser.add_argument("--output", default=str(ROOT / "runs" / "f4-spike"))
    args = parser.parse_args(argv)
    summary = run_spike(Path(args.output).resolve())
    return 0 if summary["all_met"] else 1


if __name__ == "__main__":
    raise SystemExit(main())

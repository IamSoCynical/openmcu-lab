"""Verify the firmware's I2C1 setup against the selected PB6/PB7, 100 kHz profile."""

import re


_TIMING = {4: "CR2", 28: "CCR", 32: "TRISE"}


def update_timing(log, timing):
    """Keep the last observed value of registers that Renode only tags."""
    for offset, raw in re.findall(r"i2c1: LAB CFG (4|28|32) (\d+)", log):
        timing[_TIMING[int(offset)]] = int(raw)


def check_wiring(trace, timing, pclk_mhz=8):
    start = trace.partition("i2c1: LAB GPIO ")[0]
    update_timing(start, timing)
    snapshot = dict(timing)
    # Later writes apply to the following sample, never retroactively.
    update_timing(trace[len(start):], timing)
    found = re.findall(r"i2c1: LAB GPIO (\d+) (\d+) (\d+) (\d+) (\d+) (\d+)",trace)
    if len(found) != 1 or "i2c1: LAB TX " in start or "i2c1: LAB RX " in start:
        return snapshot, ("BLOCKED", "SETUP_EVIDENCE", "缺少访问数据寄存器前的完整 I²C1 配置快照。")
    apb2, apb1, crl, cfgr, cr1, cr2 = map(int, found[0])
    snapshot.update(APB2ENR=apb2, APB1ENR=apb1, GPIOB_CRL=crl, CFGR=cfgr,
                    CR1=cr1, FREQ=cr2 & 63)
    if not (apb2 & (1 << 3) and apb1 & (1 << 21)):
        return snapshot, ("FAIL", "CLOCK_GATE", "检查 RCC 的 GPIOB 和 I²C1 时钟使能位。")
    for pin in (6,7):
        nibble = (crl >> (pin * 4)) & 15
        if nibble not in (13,14,15):
            return snapshot, ("FAIL", "PIN_MODE", f"PB{pin} 未配置为复用开漏输出，检查 GPIOB_CRL。")
    if not cr1 & 1:
        return snapshot, ("FAIL", "I2C_DISABLED", "I²C1 数据访问时 CR1.PE 为 0。")
    if pclk_mhz == 8 and cfgr & 0x7ff:
        return snapshot, ("BLOCKED", "CLOCK_PROFILE",
                         f"固件时钟树 CFGR={cfgr:#x} 与所选时钟 8 MHz HSI 不符；"
                         "预编译 ELF 的编译时钟须与所选 clock 一致，或用源码按目标时钟重建。")
    if pclk_mhz == 36 and cfgr & 0x3f3fff != 0x1d040a:
        return snapshot, ("BLOCKED", "CLOCK_PROFILE",
                         f"固件时钟树 CFGR={cfgr:#x} 与所选 72 MHz（8 MHz HSE ×9、APB1 ÷2）不符；"
                         "常见原因是固件未切到 HSE/PLL ×9（如直接沿用 8 MHz 配置）或预编译 ELF 晶振假设不符。")
    if not set(_TIMING.values()).issubset(snapshot):
        return snapshot, ("BLOCKED", "SETUP_EVIDENCE", "缺少 CR2、CCR 或 TRISE 写入证据。")
    if snapshot["FREQ"] != pclk_mhz or snapshot["CR2"] & 63 != pclk_mhz:
        return snapshot, ("FAIL", "I2C_FREQUENCY", f"I²C1 CR2.FREQ 应与 {pclk_mhz} MHz 外设时钟一致。")
    if snapshot["CCR"] & 0x8fff != pclk_mhz * 5:
        return snapshot, ("FAIL", "I2C_CCR", f"当前 100 kHz 标准模式要求 CCR = {pclk_mhz * 5}。")
    if snapshot["TRISE"] & 63 != pclk_mhz + 1:
        return snapshot, ("FAIL", "I2C_TRISE", f"当前标准模式要求 TRISE = {pclk_mhz + 1}。")
    return snapshot, None

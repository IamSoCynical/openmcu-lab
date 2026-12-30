"""Unit checks for the STM32F4 spike profile and the opt-in F4 wiring branch."""

import unittest
from pathlib import Path

from openmcu import emulator
from openmcu.f4_spike import F4_INSPECT, OTYPER_HOOK, STEPS, port_board, spike_script
from openmcu.profiles import profile
from openmcu.scenarios import ROOT
from openmcu.wiring import check_wiring, update_timing

PROF = profile("stm32f407-spike")
GPIO = "i2c1: LAB GPIO {ahb1} {apb1} {moder} {afrl} {cfgr} {cr1} {cr2}"


def f4_trace(*, ahb1=3, apb1=1 << 21, moder=0xA000, afrl=0x44000000, cfgr=0, cr1=1, cr2=16,
             otyper="192", ccr=80):
    lines = ["i2c1: LAB CFG 4 16", f"i2c1: LAB CFG 28 {ccr}", "i2c1: LAB CFG 32 17"]
    if otyper is not None:
        lines.append(f"gpioPortB: LAB OTYPER {otyper}")
    lines.append(GPIO.format(ahb1=ahb1, apb1=apb1, moder=moder, afrl=afrl, cfgr=cfgr, cr1=cr1, cr2=cr2))
    lines.append("i2c1: LAB TX 136 136 1000")
    return "\n".join(lines) + "\n"


class F4ProfileTests(unittest.TestCase):
    def check(self, **kwargs):
        timing = {}
        update_timing(f4_trace(**kwargs), timing)
        return check_wiring(f4_trace(**kwargs), timing, 16, profile=PROF)

    def test_good_f4_snapshot_passes(self):
        snapshot, issue = self.check()
        self.assertIsNone(issue)
        self.assertEqual((snapshot["GPIOB_OTYPER"], snapshot["CCR"], snapshot["FREQ"]), (192, 80, 16))

    def test_divider_caught_while_functional_model_ignores_ccr(self):
        snapshot, issue = self.check(ccr=160)
        self.assertEqual(snapshot["CCR"], 160)
        self.assertEqual(issue[:2], ("FAIL", "I2C_CCR"))

    def test_open_drain_and_mode_checks(self):
        self.assertEqual(self.check(otyper="0")[1][1], "PIN_MODE")
        self.assertEqual(self.check(otyper=None)[1][1], "PIN_MODE")
        self.assertEqual(self.check(moder=0x5000)[1][1], "PIN_MODE")
        self.assertEqual(self.check(afrl=0x11000000)[1][1], "PIN_MODE")

    def test_clock_gate_and_profile_checks(self):
        self.assertEqual(self.check(ahb1=1)[1][1], "CLOCK_GATE")
        self.assertEqual(self.check(apb1=0)[1][1], "CLOCK_GATE")
        self.assertEqual(self.check(cfgr=2)[1][:2], ("BLOCKED", "CLOCK_PROFILE"))

    def test_missing_snapshot_blocked(self):
        _, issue = check_wiring("i2c1: LAB TX 136 136 1\n", {}, 16, profile=PROF)
        self.assertEqual(issue[:2], ("BLOCKED", "SETUP_EVIDENCE"))

    def test_f1_default_snapshot_has_no_f4_keys(self):
        trace = ("i2c1: LAB CFG 4 8\ni2c1: LAB CFG 28 40\ni2c1: LAB CFG 32 9\n"
                 "i2c1: LAB GPIO 12 2097152 4278190080 0 1 8\ni2c1: LAB TX 136 136 100\n")
        snapshot, issue = check_wiring(trace, {})
        self.assertIsNone(issue)
        self.assertNotIn("GPIOB_OTYPER", snapshot)
        self.assertIn("GPIOB_CRL", snapshot)

    def test_spike_script_only_changes_inspect_and_mips(self):
        stock = emulator.script(STEPS, clock_mhz=8)
        spike = spike_script(STEPS)
        restored = (spike.replace(F4_INSPECT, emulator.INSPECT_I2C.strip())
                    .replace('log "LAB AUDIT 1"\n' + OTYPER_HOOK, 'log "LAB AUDIT 1"', 1)
                    .replace("sysbus.cpu PerformanceInMips 16", "sysbus.cpu PerformanceInMips 8"))
        self.assertEqual(restored, stock)

    def test_board_port_is_isolated_and_strict(self):
        source = (ROOT / "firmware" / "board.c").read_text(encoding="utf-8")
        ported = port_board(source, "good")
        self.assertIn("0x40023830", ported)
        self.assertNotIn("GPIOB_CRL", ported)
        with self.assertRaises(ValueError):
            port_board(source.replace("I2C_CR2 = 8u;", "I2C_CR2 = 9u;"), "good")

    def test_profile_alias_and_extra_board_controls(self):
        self.assertEqual(profile("stm32f407-spike")["key"], "stm32f407")
        source = (ROOT / "firmware" / "board.c").read_text(encoding="utf-8")
        self.assertIn("RCC_APB1ENR &= ~(1u << 21);", port_board(source, "no_clock"))
        self.assertIn("I2C_TRISE = 9u;", port_board(source, "rise"))
        with self.assertRaises(ValueError):
            port_board(source, "clock_values")

    def test_emulator_main_chain_profile_script(self):
        self.assertEqual(emulator.script(STEPS, mcu_profile=PROF), spike_script(STEPS))
        self.assertEqual(emulator.script(STEPS), emulator.script(STEPS, mcu_profile=None))
        with self.assertRaises(ValueError):
            emulator.script(STEPS, mcu_profile=PROF, clock_mhz=72)

    def test_f4_peripheral_boards_and_scripts(self):
        from openmcu.devices import AHT20, BME280
        from openmcu.profiles import F4_SENSOR_VARIANTS
        from openmcu.emulator import profile_board_bytes
        a_board = profile_board_bytes(AHT20, None, PROF)
        self.assertIn(b"aht20: I2C.LabAht20 @ i2c1 0x38", a_board)
        self.assertNotIn(b"sht45: I2C.SHT45", a_board)
        b_board = profile_board_bytes(BME280, 0x77, PROF)
        self.assertIn(b"bme280: I2C.BME280 @ i2c1 0x77", b_board)
        a_script = emulator.script(AHT20.steps(), AHT20, mcu_profile=PROF)
        self.assertIn("include $ORIGIN/LabAht20.cs", a_script)
        self.assertIn("PerformanceInMips 16", a_script)
        self.assertIn(F4_INSPECT, a_script)
        b_script = emulator.script(BME280.steps(), BME280, mcu_profile=PROF)
        self.assertIn("PerformanceInMips 16", b_script)
        self.assertNotIn("skip_crc", F4_SENSOR_VARIANTS["bme280"])
        self.assertIn("ignore_busy", F4_SENSOR_VARIANTS["aht20"])

    def test_parser_qualify_mcu_keeps_wiring_flag(self):
        from lab import parser
        ns = parser().parse_args(["qualify", "--mcu", "stm32f407", "--wiring"])
        self.assertEqual((ns.action, ns.mcu, ns.wiring), ("qualify", "stm32f407", True))
        self.assertFalse(hasattr(ns, "variant"))
        run_ns = parser().parse_args(["run", "--mcu", "stm32f407"])
        self.assertEqual(run_ns.variant, "good")

    def test_run_batch_profile_guards_reject_before_running(self):
        import tempfile
        from openmcu.experiment import run_batch
        with tempfile.TemporaryDirectory() as tmp:
            for kwargs in (
                {"clock_mhz": 72},
                {"project": object()},
                {"driver": Path("decoder.c")},
            ):
                with self.assertRaises(ValueError):
                    run_batch(Path(tmp) / "g", STEPS, ["good"], mcu_profile=PROF, **kwargs)
            with self.assertRaises(ValueError):
                run_batch(Path(tmp) / "g2", STEPS, ["cube"], mcu_profile=PROF)


if __name__ == "__main__":
    unittest.main()

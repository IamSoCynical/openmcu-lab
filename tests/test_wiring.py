"""Verify the board configuration checks for both clock profiles without a simulator."""

import hashlib
import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

from openmcu.build import WIRING_CONTROLS, copy_example, mutate
from openmcu.devices import RCC_MODEL, SHT45, board_bytes
from openmcu.emulator import script
from openmcu.experiment import check_run, expected_codes
from openmcu.project import test_plan
from openmcu.scenarios import ROOT
from openmcu.wiring import check_wiring

DEMO = ROOT / "demo" / "clock72"
GPIO = "i2c1: LAB GPIO {apb2} {apb1} {crl} {cfgr} {cr1} {cr2}"
TIMING = "i2c1: LAB CFG 4 {freq}\ni2c1: LAB CFG 28 {ccr}\ni2c1: LAB CFG 32 {trise}\n"
GATES = (1 << 14 | 1 << 3 | 1 << 2 | 1, 1 << 21)  # USART1, GPIOB, GPIOA, AFIO; I2C1
OPEN_DRAIN = 0xFF000000
CFGR = {"hsi": 0, "pll": 0x1D040A}


def trace(pclk=8, *, gates=GATES, crl=OPEN_DRAIN, cfgr=None, cr1=1, freq=None, ccr=None, triese=None,
          before=""):
    freq = pclk if freq is None else freq
    ccr = pclk * 5 if ccr is None else ccr
    triese = pclk + 1 if triese is None else triese
    tree = CFGR["hsi" if pclk == 8 else "pll"] if cfgr is None else cfgr
    return (before + "i2c1: LAB CASE 1\n" + TIMING.format(freq=freq, ccr=ccr, trise=triese)
            + GPIO.format(apb2=gates[0], apb1=gates[1], crl=crl, cfgr=tree, cr1=cr1, cr2=freq) + "\n"
            + "i2c1: LAB TX 136 136 1\n")


class BoardConfiguration(unittest.TestCase):
    def test_both_clock_profiles_pass_with_matching_registers(self):
        for pclk in (8, 36):
            snapshot, issue = check_wiring(trace(pclk), {}, pclk)
            self.assertIsNone(issue, (pclk, snapshot))
            self.assertEqual((snapshot["FREQ"], snapshot["CCR"], snapshot["TRISE"]), (pclk, pclk * 5, pclk + 1))

    def test_register_faults_are_named_before_timing_is_judged(self):
        cases = {
            "CLOCK_GATE": trace(gates=(1 << 3, 0)),
            "PIN_MODE": trace(crl=0xBB000000),
            "I2C_DISABLED": trace(cr1=0),
            "I2C_FREQUENCY": trace(freq=36),
            "I2C_CCR": trace(ccr=80),
            "I2C_TRISE": trace(triese=5),
        }
        for code, evidence in cases.items():
            self.assertEqual(check_wiring(evidence, {})[1][:2], ("FAIL", code), code)
        self.assertEqual(check_wiring(trace(36, freq=8), {}, 36)[1][:2], ("FAIL", "I2C_FREQUENCY"))
        self.assertEqual(check_wiring(trace(36, ccr=40), {}, 36)[1][:2], ("FAIL", "I2C_CCR"))

    def test_other_clock_trees_and_partial_evidence_are_blocked(self):
        self.assertEqual(check_wiring(trace(cfgr=0x1D040A), {})[1][:2], ("BLOCKED", "CLOCK_PROFILE"))
        self.assertEqual(check_wiring(trace(36, cfgr=0), {}, 36)[1][:2], ("BLOCKED", "CLOCK_PROFILE"))
        missing = trace().replace("i2c1: LAB CFG 28 40\n", "")
        self.assertEqual(check_wiring(missing, {})[1][:2], ("BLOCKED", "SETUP_EVIDENCE"))
        # Bus traffic before the first data-register access hides the setup snapshot.
        early = trace(before="i2c1: LAB TX 136 136 1\n")
        self.assertEqual(check_wiring(early, {})[1][:2], ("BLOCKED", "SETUP_EVIDENCE"))
        double = trace() + GPIO.format(apb2=1, apb1=1, crl=1, cfgr=0, cr1=1, cr2=8) + "\n"
        self.assertEqual(check_wiring(double, {})[1][:2], ("BLOCKED", "SETUP_EVIDENCE"))

    def test_board_description_keeps_the_historical_8_mhz_bytes(self):
        original = (ROOT / "platform" / "stm32f103.repl").read_bytes()
        self.assertEqual(board_bytes(SHT45, None), original)
        fast = board_bytes(SHT45, None, 72)
        self.assertIn(b"Miscellaneous.LabF103Rcc @ sysbus 0x40021000", fast)
        self.assertIn(b"systickFrequency: 72000000", fast)
        self.assertNotIn(b"Memory.ArrayMemory @ sysbus 0x40021000", fast)
        for bad in (0, 9, "72", 72.0, None):
            with self.assertRaises(ValueError):
                board_bytes(SHT45, None, bad)

    def test_monitor_script_loads_the_clock_model_only_for_72_mhz(self):
        steps = SHT45.steps()
        self.assertNotIn("LabF103Rcc", script(steps))
        fast = script(steps, clock_mhz=72)
        self.assertEqual(fast.count("include $ORIGIN/LabF103Rcc.cs"), 1)
        self.assertEqual(fast.count("sysbus.cpu PerformanceInMips 72"), 1)
        self.assertNotIn("PerformanceInMips 8", fast)
        with self.assertRaises(ValueError):
            script(steps, clock_mhz=9)

    def test_clock_value_control_targets_the_other_profile(self):
        self.assertEqual(set(expected_codes("clock_values")), {"I2C_FREQUENCY"})
        for clock, wanted in ((8, "I2C_CR2 = 36u;"), (72, "I2C_CR2 = 8u;")):
            with tempfile.TemporaryDirectory() as tmp:
                dest = Path(tmp) / "src"
                copy_example(dest, "clock_values", clock_mhz=clock)
                board = (dest / "board.c").read_text(encoding="utf-8")
                self.assertIn(wanted, board)
                self.assertNotIn("I2C_CR2 = 36u;" if clock == 72 else "I2C_CR2 = 8u;", board)
                self.assertTrue((Path(tmp) / "control.diff").is_file())
        self.assertEqual(set(WIRING_CONTROLS), {"push_pull", "no_clock", "divider", "rise", "clock_values"})

    def test_cli_and_plan_expose_the_clock(self):
        sys.path.insert(0, str(ROOT))
        from lab import parser
        options = parser()
        for action in ("run", "qualify", "compare", "inspect"):
            args = options.parse_args([action] + (["a", "b"] if action == "compare" else []) + ["--clock", "72"])
            self.assertEqual(args.clock, 72)
            with self.assertRaises(SystemExit):
                options.parse_args([action] + (["a", "b"] if action == "compare" else []) + ["--clock", "9"])
        self.assertEqual(options.parse_args(["run"]).clock, 8)
        self.assertEqual(test_plan(SHT45, None, clock_mhz=72)["pclk1_mhz"], 36)
        self.assertIn("72 MHz PLL", test_plan(SHT45, None, clock_mhz=72)["target"])
        self.assertIn("8 MHz HSI", test_plan(SHT45, None)["target"])

    def test_saved_experiments_bind_their_clock_and_model(self):
        index = check_run(DEMO)
        self.assertEqual(index["clock_mhz"], 72)
        self.assertEqual(index["rcc_sha256"], hashlib.sha256(RCC_MODEL.read_bytes()).hexdigest())
        self.assertEqual(len(index["entries"]), 12)
        self.assertTrue(all(row["matched"] for row in index["entries"]))
        with tempfile.TemporaryDirectory() as tmp:
            shutil.copyfile(DEMO / "result.json", Path(tmp) / "result.json")
            data = json.loads((Path(tmp) / "result.json").read_text(encoding="utf-8"))
            for bad in (7, "72", 72.0):
                data["clock_mhz"] = bad
                (Path(tmp) / "result.json").write_text(json.dumps(data), encoding="utf-8")
                with self.assertRaisesRegex(ValueError, "Unsupported experiment clock"):
                    check_run(tmp)
    def test_studio_clock_requests_and_plan(self):
        from openmcu.report import page
        from openmcu.studio import parse_request
        steps = [s.record() for s in SHT45.steps()]
        published = {"/": DEMO, "/wiring": ROOT / "demo" / "wiring"}
        *_, clock, mcu = parse_request({"source": "/", "steps": steps, "variants": ["good"]}, published)
        self.assertEqual((clock, mcu), (72, "stm32f103"))
        result = parse_request({"source": "/wiring", "steps": steps, "variants": ["good", "push_pull"],
                                "clock": 72}, published)
        self.assertEqual((result[-2], result[4], result[-1]), (72, False, "stm32f103"))
        for bad in (True, 72.0, "72", 16):
            with self.assertRaisesRegex(ValueError, "8 MHz 或 72 MHz"):
                parse_request({"source": "/", "steps": steps, "variants": ["good"], "clock": bad}, published)
        # Non-built-in images cannot be recompiled at another clock.
        comparison = ROOT / "demo" / "comparison"
        if (comparison / "result.json").is_file():
            with self.assertRaisesRegex(ValueError, "切换时钟重新构建"):
                parse_request({"source": "/cmp", "steps": steps, "variants": ["before"], "clock": 72},
                              {"/cmp": comparison})
        html = page(DEMO, check_run(DEMO), live=True)
        payload = json.loads(html.split('<script type="application/json" id="data">', 1)[1]
                             .split("</script>", 1)[0])
        self.assertEqual(payload["plans"]["sht45"]["clock_mhz"], 72)
        self.assertIn('id="clockSelect"', html)


if __name__ == "__main__":
    unittest.main()

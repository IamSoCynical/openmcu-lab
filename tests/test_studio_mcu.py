"""Tests for web studio MCU selection and the self-contained docs dialog."""

import json
import unittest

from openmcu.experiment import check_run, load_json
from openmcu.profiles import variants_for, profile
from openmcu.report import page
from openmcu.scenarios import ROOT, read_steps
from openmcu.swap import SWAP_SCENARIO
from openmcu.studio import parse_request

DEMO_F103 = ROOT / "demo" / "clock72"
DEMO_F4 = ROOT / "demo" / "f4-sht45"


class StudioMcuDocsTests(unittest.TestCase):
    def setUp(self):
        self.steps = [s.record() for s in read_steps(ROOT / "scenarios" / "sht45.json")]
        self.published = {"/f103": DEMO_F103, "/f4": DEMO_F4, "/swap": ROOT / "demo" / "swap"}

    def test_default_and_cross_mcu_from_72mhz_f103(self):
        *_, clock, mcu = parse_request({"source": "/f103", "steps": self.steps, "variants": ["good"]}, self.published)
        self.assertEqual((clock, mcu), (72, "stm32f103"))
        # F4 normalizes an omitted clock from a 72 MHz source batch to clock=8 (fixed 16 MHz HSI profile).
        result = parse_request({"source": "/f103", "steps": self.steps, "variants": ["good", "swapped"],
                                "mcu": "stm32f407"}, self.published)
        self.assertEqual((result[-2], result[-1]), (8, "stm32f407"))

    def test_back_to_f103_and_bad_inputs_rejected(self):
        result = parse_request({"source": "/f4", "steps": self.steps, "variants": ["good"],
                                "mcu": "stm32f103", "clock": 72}, self.published)
        self.assertEqual((result[-2], result[-1]), (72, "stm32f103"))
        for bad in ("stm32h7", 123, True, None):
            with self.assertRaisesRegex(ValueError, "stm32f103 或 stm32f407"):
                parse_request({"source": "/f103", "steps": self.steps, "variants": ["good"], "mcu": bad}, self.published)
        with self.assertRaisesRegex(ValueError, "固定 16 MHz HSI"):
            parse_request({"source": "/f103", "steps": self.steps, "variants": ["good"],
                           "mcu": "stm32f407", "clock": 72}, self.published)

    def test_non_rebuildable_variant_and_swap_guard(self):
        from openmcu.devices import SHT45
        from openmcu.studio import check_mcu_rebuild
        self.assertNotIn("clock_values", variants_for(profile("stm32f407"), "sht45"))
        with self.assertRaisesRegex(ValueError, "不支持在网页按 stm32f407"):
            check_mcu_rebuild({"images": {"clock_values": "x"}}, "stm32f407", ["clock_values"], SHT45)
        if (ROOT / "demo" / "swap" / "result.json").is_file():
            swap_steps = [s.record() for s in read_steps(SWAP_SCENARIO)]
            first = next(iter(load_json(ROOT / "demo" / "swap" / "result.json")["images"]))
            with self.assertRaisesRegex(ValueError, "换型实验暂不支持在网页切换 MCU"):
                parse_request({"source": "/swap", "steps": swap_steps, "variants": [first], "mcu": "stm32f407"},
                              self.published)

    def test_page_includes_docs_and_mcu_in_live_and_offline(self):
        index = check_run(DEMO_F4)
        for live in (True, False):
            html = page(DEMO_F4, index, live=live)
            for marker in ('id="openDocs"', 'id="docsDialog"', 'id="closeDocs"', 'id="mcuSelect"',
                           'docs · 怎么做', 'mcu="stm32f407"'):
                self.assertIn(marker, html)
        html = page(DEMO_F4, index, live=True)
        payload = json.loads(html.split('<script type="application/json" id="data">', 1)[1]
                             .split("</script>", 1)[0])
        self.assertEqual(payload["mcu_profile"], "stm32f407")


if __name__ == "__main__":
    unittest.main()

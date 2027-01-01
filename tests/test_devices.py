"""Verify independent driver ingestion and the evidence boundaries of the replacement lab."""

import json
import base64
import shutil
import tempfile
import unittest
from pathlib import Path

from openmcu.bench import check_bus, compare_bus, recorded_steps, review
from openmcu.conversion import (Calibration, RENODE_CALIBRATION, aht_crc, aht_values,
                                hs300_frame, hs300_stale, hs300_values, signed12)
from openmcu.devices import AHT20, BME280, HS3001, SHT45
from openmcu.diagnosis import diagnose
from openmcu.discovery import read_configuration
from openmcu.emulator import script
from openmcu.experiment import check_run, load_json
from openmcu.imports import copy_inputs, input_path, selected_input
from openmcu.judge import judge_step, parse_uart, startup_evidence
from openmcu.project import inspect_project, read_project
from openmcu.report import page
from openmcu.repair import holdout_steps, prepare_candidate, propose
from openmcu.retest import comparison_counts
from openmcu.scenarios import ROOT, Step, parse_steps
from openmcu.signals import objects, read_signals, resolve_signals, sample_memory
from openmcu.studio import parse_request
from openmcu.swap import select_sensors


DEMO = ROOT / "demo"
AHT = "189999A6000050"
BME = "FFF6507060D07A9E"
TRIM = "00800080000001000100000000000000000000000040000000006901001421031e"


class PhysicalFrames(unittest.TestCase):
    def test_aht20_packed_word_and_crc(self):
        frame = bytes.fromhex(AHT)
        self.assertEqual(aht_values(frame), (2500, 6000))
        self.assertTrue(aht_crc(frame))
        for bit in range(56):
            bad = bytearray(frame)
            bad[bit // 8] ^= 1 << (bit % 8)
            self.assertFalse(aht_crc(bad))
        step = recorded_steps(review([f"SAMPLE {AHT} OK -1 0"], "file", AHT20))[0]
        self.assertEqual((step.temp, step.rh), (25, 60))
        with self.assertRaises(ValueError):
            SHT45.validate([step])
        self.assertEqual(parse_steps([step.record()]), [step])

    def test_busy_status_alone_cannot_be_a_data_frame(self):
        self.assertEqual(parse_uart("STATUS 98 BUSY", AHT20)["status"], "BUSY")
        self.assertIsNone(parse_uart("STATUS 98 BUSY", SHT45))
        with self.assertRaises(ValueError):
            recorded_steps(review(["STATUS 98 BUSY"], "file", AHT20))
        with self.assertRaises(ValueError):
            recorded_steps(review(["SAMPLE 989999A6000050 BUSY"], "file", AHT20))

    def test_bme280_compensation_and_negative_trim(self):
        self.assertEqual(Calibration.decode(bytes.fromhex(TRIM)), RENODE_CALIBRATION)
        self.assertEqual([signed12(x) for x in (0x7ff,0x800,0xfff)], [2047,-2048,-1])
        self.assertEqual(RENODE_CALIBRATION.values(bytes.fromhex(BME)), (2500,6023))
        self.assertEqual(RENODE_CALIBRATION.values(bytes.fromhex("FFF65087B730654A")), (-1233,3002))
        trim = bytearray.fromhex(TRIM)
        trim[-4:] = b"\xff\x0e\x80\xfe"
        calibration = Calibration.decode(trim)
        self.assertEqual((calibration.h4,calibration.h5,calibration.h6), (-2,-2048,-2))

    def test_calibration_provenance(self):
        log = [f"SAMPLE {BME} OK 2500 6023"]
        self.assertEqual(review(log, "file", BME280)["verdict"], "BLOCKED")
        self.assertEqual(review(log, "file", BME280, TRIM)["verdict"], "PASS")
        with self.assertRaises(ValueError):
            recorded_steps(review(log, "file", BME280))
        step = recorded_steps(review(log, "file", BME280, TRIM))[0]
        self.assertEqual(step.rh, 60.23)
        self.assertEqual(step.trim, TRIM)
        with self.assertRaises(ValueError):
            BME280.validate([step, Step("mix", 20, 20)])
        with self.assertRaises(ValueError):
            parse_steps([{**step.record(), "trim": "ff"}])
        self.assertIn("position = ix - 2", script([step], BME280))

    def test_hs3001_status_bits_and_model_frames(self):
        # The Renode 1.17.1 model snaps the stimulus to the 14-bit grid, so
        # 25 °C decodes to 25.01 °C. The replication matches byte for byte.
        frame = hs300_frame(25, 60)
        self.assertEqual(frame.hex().upper(), "266864DC")
        self.assertEqual(hs300_values(frame), (2501, 6001))
        self.assertEqual(hs300_values(bytes.fromhex("00000010")), (-3996, 0))
        self.assertFalse(hs300_stale(frame))
        stale = bytes.fromhex("634E60F8")
        self.assertTrue(hs300_stale(stale))
        self.assertEqual(hs300_values(stale), (2250, 5517))
        step = Step("陈旧", 22.5, 55.17, "frame", stale.hex().upper())
        self.assertEqual(step.expected_status, "BUSY")
        fresh = Step("有效", 22.5, 55.17, "frame", "234E60F8")
        self.assertEqual(fresh.expected_status, "OK")
        with self.assertRaises(ValueError):
            Step("命令态", 1, 1, "frame", "C34E60F8")
        self.assertEqual(parse_uart(f"SAMPLE {stale.hex().upper()} BUSY", HS3001)["status"], "BUSY")
        self.assertIsNone(parse_uart(f"SAMPLE {stale.hex().upper()} BUSY", SHT45))
        replayed = recorded_steps(review([f"SAMPLE {stale.hex().upper()} BUSY"], "file", HS3001))[0]
        self.assertEqual((replayed.temp, replayed.rh), (22.5, 55.17))
        HS3001.validate([replayed, step, fresh])

    def test_boot_calibration_cannot_be_assumed(self):
        trace = (DEMO / "bme280/good/r01/renode.log").read_text(encoding="utf-8").split("LAB CASE 1")[0]
        self.assertIsNone(startup_evidence(trace, BME280, 0x76)[1])
        self.assertIsNotNone(startup_evidence(trace, BME280, 0x77)[1])
        for change in (trace.replace("LAB RX 3 ", "missing "), trace.replace("LAB RX 29 105 105","LAB RX 29 36 36"),
                       trace.replace("LAB TX 208 208", "LAB TX 207 207")):
            self.assertIsNotNone(startup_evidence(change, BME280, 0x76)[1])

    def test_missing_probe_and_missed_crc_injection_block(self):
        path = DEMO / "upstream/aht20/project/r01"
        trace = (path / "renode.log").read_text(encoding="utf-8")
        trace = trace.split("LAB CASE 1\n")[1].split("LAB CASE 2\n")[0]
        uart = (path / "01.uart").read_text().strip()
        self.assertEqual(judge_step({"uart": uart}, Step("a",25,60), trace,AHT20)[0], "PASS")
        self.assertEqual(judge_step({"uart": uart}, Step("a",25,60,"crc"), trace,AHT20)[0], "BLOCKED")
        self.assertEqual(judge_step({"uart": uart}, Step("a",25,60), trace.replace("RX 1 ","RX 9 "),AHT20)[0], "BLOCKED")


class SelectionAndProject(unittest.TestCase):
    def test_swap_does_not_count_other_candidates_as_occupied(self):
        pre = compare_bus(select_sensors(), ["adc=0x44"], 3.3, 20)
        self.assertEqual([v["verdict"] for v in pre.values()],
                         ["FAIL","FAIL","PASS","FAIL"])
        self.assertFalse(pre["aht20"]["conflicts"])
        self.assertEqual(pre["bme280"]["available_alternates"], ["0x77"])
        # HS3001 defaults to the same address as the occupied slot.
        self.assertEqual(pre["hs3001"]["conflicts"],
                         [{"address": "0x44", "devices": ["HS3001", "adc"]}])
        self.assertEqual(check_bus(["x=0x76"], sensor=BME280, address=0x77)["verdict"], "PASS")
        with self.assertRaises(ValueError):
            check_bus([], sensor=BME280, address=0x44)
        with self.assertRaises(ValueError):
            select_sensors(["bme280","bme280"])

    def test_timing_budget_boundaries(self):
        for sensor, wait, floor in [(SHT45,10,10.81),(AHT20,81,82.08),(BME280,10,11.26),
                                    (HS3001,34,34.54)]:
            self.assertEqual(check_bus([],3.3,floor,wait,sensor=sensor)["verdict"], "FAIL")
            self.assertEqual(check_bus([],3.3,floor+0.01,wait,sensor=sensor)["verdict"], "PASS")
        self.assertEqual(check_bus([],3.3,86.2,85,sensor=AHT20,bus_bytes=14)["verdict"],"FAIL")
        self.assertEqual(len(check_bus([],sensor=AHT20)["missing"]), 3)

    def test_auto_profiles_and_explicit_scope(self):
        for name, key in [("sht45/sensirion", "sht45"), ("aht20/libdriver", "aht20"),
                          ("bme280/bosch", "bme280")]:
            project = read_project(ROOT / "examples" / name)
            self.assertEqual(project.sensor.key, key)
            self.assertTrue(project.adapter.is_file())
            self.assertIsNotNone(project.license)
        with self.assertRaises(ValueError):
            read_project(ROOT / "examples")
        with self.assertRaises(ValueError):
            inspect_project(ROOT / "examples" / "bme280", "sht45")

    def test_project_input_boundary(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / "sensor.c").write_text("int x;")
            manifest = root / "openmcu.json"
            for bad in [{"sources":["../sensor.c"]}, {"defines":{"X":"-Isrc"}},
                        {"sources":["sensor.c","sensor.c"]}, {"command":"run"}]:
                manifest.write_text(json.dumps({"sensor":"sht45","sources":["sensor.c"],**bad}))
                with self.assertRaises(ValueError):
                    read_project(root)

    def test_cubemx_and_keil_detection(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "device.ioc"
            text = ("Mcu.UserName=STM32F103C8Tx\nRCC.SYSCLKFreq_VALUE=8000000\n"
                    "PB6.Signal=I2C1_SCL\nPB7.Signal=I2C1_SDA\nPA9.Signal=USART1_TX\nPA10.Signal=USART1_RX\n")
            path.write_text(text)
            self.assertEqual(read_configuration(path)[0]["status"],"MATCH")
            path.write_text(text.replace("PB6","PB8").replace("8000000","72000000"))
            self.assertEqual(len(read_configuration(path)[0]["conflicts"]),2)
            path = path.with_suffix(".uvprojx")
            path.write_text("<Project><Targets><Target><TargetOption><TargetCommonOption>"
                            "<Device>STM32F407ZGTx</Device></TargetCommonOption></TargetOption>"
                            "</Target></Targets></Project>")
            self.assertEqual(read_configuration(path)[0]["status"],"CONFLICT")
            path = path.with_name("platformio.ini")
            path.write_text("[env]\nframework=stm32cube\n[env:test]\nboard=bluepill_f103c8\n")
            profile = read_configuration(path)[0]
            self.assertEqual(profile["framework"],"stm32cube")
            self.assertEqual(profile["status"],"INCOMPLETE")

    def test_verified_swap_and_retest(self):
        d = check_run(DEMO / "upstream")
        self.assertEqual(d["preflight"]["aht20"]["bus_clocks"],126)
        self.assertEqual(d["outcomes"], {"sht45":"CONFLICT","aht20":"CONFLICT","bme280":"PASS"})
        index = check_run(DEMO / "retest")
        changes = comparison_counts(DEMO / "retest", index)
        self.assertEqual(len(changes["fixed"]), 9)
        self.assertFalse(changes["regressed"])
        self.assertTrue("BME280" in page(DEMO / "retest",index))

    def test_mutated_evidence_and_untrusted_route(self):
        with tempfile.TemporaryDirectory() as temp:
            dest = Path(temp) / "copy"
            shutil.copytree(DEMO / "swap", dest)
            model = dest / "aht20/good/r01/LabAht20.cs"
            original = model.read_bytes()
            model.write_bytes(original + b"// changed")
            with self.assertRaises(ValueError):
                check_run(dest)
            model.write_bytes(original)
            file = dest / "result.json"
            data = load_json(file)
            data["outcomes"]["aht20"] = "PASS"
            file.write_text(json.dumps(data))
            with self.assertRaises(ValueError):
                check_run(dest)
        with self.assertRaises(ValueError):
            parse_request({"source":"../lab.py"}, {"/":DEMO / "swap"})


class DriverWorkflow(unittest.TestCase):
    def test_only_unique_explanations_with_corresponding_code_are_repaired(self):
        samples = [("aht20","overflow","overflow_rh"), ("bme280","scale","q10")]
        for key, variant, cause in samples:
            baseline = DEMO / key
            result = check_run(baseline)
            detail = diagnose(baseline,variant,index=result)
            edit = propose(detail)
            self.assertEqual(edit["hypothesis"],cause)
            self.assertEqual(len(detail["hypotheses"][0]["matches"]), len(detail["failed_steps"]))
            self.assertIsNone(propose({**detail,"locations":detail["locations"] * 2}))
            self.assertIsNone(propose({**detail,"location_count":99}))
            duplicates = [{**m,"expected":42} for m in detail["hypotheses"][0]["matches"]]
            hypothesis = {**detail["hypotheses"][0],"matches":duplicates}
            self.assertIsNone(propose({**detail,"hypotheses":[hypothesis]}))
            self.assertIsNone(propose({**detail,"failed_steps":[1]}))
            self.assertIsNone(propose({**detail,"verdict":"BLOCKED"}))
            self.assertIsNone(propose(diagnose(baseline,"silent",index=result)))
            self.assertIsNone(propose(diagnose(baseline,"stuck",index=result)))
            with tempfile.TemporaryDirectory() as temp:
                root = Path(temp)
                manifest = result["projects"][variant]
                modified = prepare_candidate(baseline / variant,root / "try",manifest,edit)
                self.assertNotEqual(modified["files"][edit["file"]],manifest["files"][edit["file"]])
                actual = (root / "try/project" / edit["file"]).read_bytes()
                old = (baseline / variant / "project" / edit["file"]).read_bytes()
                expected = (baseline / "good/project" / edit["file"]).read_bytes()
                self.assertEqual(actual.splitlines(),expected.splitlines())
                self.assertEqual(actual,old.replace(edit["old"].encode(),edit["new"].encode(),1))
                self.assertIn(edit["new"],(root / "change.diff").read_text())
                self.assertEqual(check_run(baseline),result)

    def test_challenge_set_is_disjoint_and_repeatable(self):
        initial = holdout_steps([])
        additional = holdout_steps(initial)
        self.assertEqual(additional,holdout_steps(initial))
        self.assertEqual(len(set(initial + additional)),16)
        self.assertFalse({(s.temp,s.rh) for s in initial} & {(s.temp,s.rh) for s in additional})

    def test_incomplete_or_changed_additional_evidence_is_blocked(self):
        with tempfile.TemporaryDirectory() as temp:
            dest = Path(temp) / "repair"
            shutil.copytree(DEMO / "repair-aht20", dest)
            self.assertEqual(check_run(dest)["exit"],0)
            output = dest / "holdout/after/r01/01.uart"
            original = output.read_bytes()
            output.write_bytes(original[:4])
            with self.assertRaises(ValueError):
                check_run(dest)
            output.write_bytes(original)
            summary = load_json(dest / "repair.json")
            summary["holdout_steps"] = 0
            (dest / "repair.json").write_text(json.dumps(summary))
            with self.assertRaises(ValueError):
                check_run(dest)

    def test_import_only_explicit_inputs(self):
        for name in ("../driver.c","C:/driver.c","missing//a.h","x/../../a.c",
                     "root/.git/item.c","root\\other.c","name.c:child"):
            with self.assertRaises(ValueError):
                input_path(name)
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            with self.assertRaises(ValueError):
                copy_inputs(root,[{"name":"script.cmd","data":""}],"project")
            with self.assertRaises(ValueError):
                copy_inputs(root,[{"name":"a.c","data":"bad??"}],"driver")
        encoded = base64.b64encode((ROOT / "firmware/sht45.c").read_bytes()).decode()
        spec = {"kind":"driver","files":[{"name":"driver.c","data":encoded}]}
        with selected_input(spec) as (plan,sensor,addr,project,driver,elf):
            self.assertEqual((sensor,addr),(SHT45,0x44))
            self.assertIsNone(elf)
            self.assertTrue(driver.is_file())
            self.assertEqual(plan["file"],"driver.c")
        self.assertFalse(driver.exists())
        with self.assertRaises(ValueError):
            with selected_input({"kind":"connected","path":"not-a-local-option"}):
                self.fail("A browser request must not provide arbitrary local paths")


class PeriodicFirmware(unittest.TestCase):
    def setUp(self):
        self.path = DEMO / "periodic"
        self.elf = self.path / "after/firmware.elf"
        self.mapping = read_signals(ROOT / "examples/periodic/signals.json")

    def test_sram_without_uart(self):
        index = check_run(self.path)
        self.assertEqual(self.mapping, index["signals"])
        self.assertEqual(index["entries"][1]["counts"],{"PASS":12})
        self.assertEqual(index["entries"][0]["codes"]["BYTE_ORDER"],8)
        self.assertNotIn("usart1",script(SHT45.steps(),signals=self.mapping))
        record = load_json(self.path / "after/r01/evidence.json")
        self.assertEqual(record["rows"][6]["observed"]["temp"],-1234)
        self.assertNotIn("temp",record["rows"][3]["observed"])
        self.assertEqual(record["rows"][3]["memory"]["temp"],4000)
        self.assertEqual(record["rows"][3]["uart"],"")

    def test_memory_word_alignment_and_incoherent_snapshots(self):
        fields = resolve_signals(self.elf,self.mapping)
        self.assertEqual(objects(self.elf)["room_humidity"]["bytes"],2)
        log = (self.path / "after/r01/renode.log").read_text(encoding="utf-8")
        trace = log.split("LAB CASE 1\n")[1].split("LAB CASE 2\n")[0]
        self.assertEqual(sample_memory(trace,1,fields)["rh"],6000)
        self.assertIsNone(sample_memory(trace.replace("LAB MEM 1 rh","LAB MEM 2 rh"),1,fields))
        self.assertIsNone(sample_memory(trace + trace,1,fields))
        self.assertIsNone(sample_memory(trace.replace("393216000","123",1),1,fields))

    def test_mapped_variables_and_codes_are_bounded(self):
        for overrides in [{"rh":"missing"}, {"temp":"sample_status"}, {"status":"x');bad"},
                          {"codes":{"OK":0,"BUS_ERROR":0}}, {"period_ms":0}, {"boot_ms":True},
                          {"codes":{"OK":256}}, {"rh":"samples_completed"}]:
            with self.assertRaises(ValueError):
                resolve_signals(self.elf,{**self.mapping,**overrides})


if __name__ == "__main__":
    unittest.main()

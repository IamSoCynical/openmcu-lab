"""Regression cases for previously ambiguous success, failed injection and record replay."""

from pathlib import Path
import tempfile
import unittest

from openmcu.bench import check_bus, recorded_steps, review, review_log
from openmcu.build import check_elf
from openmcu.emulator import script
from openmcu.experiment import evaluate, exit_code, save_json, check_run, summarize, sha
from openmcu.judge import judge_step, inspect_run
from openmcu.scenarios import Step, checksum, parse_steps, physical_values, valid_checksums

FRAME = bytes.fromhex("5F161A872A51")
NORMAL = "SAMPLE 5F161A872A51 OK 2000 6000"
STEP = Step("room", 20, 60)
PROCESS = {"exit": 0, "timeout": False, "pid": 42, "seconds": 0.1}


def bus_trace(wait=10000, flip=0):
    log = ["i2c1: LAB TX 136 136 100", "i2c1: LAB TX 253 253 120",
           f"i2c1: LAB TX 137 137 {120 + wait}"]
    for i, original in enumerate(FRAME, 1):
        changed = original ^ int(i == flip)
        log.append(f"i2c1: LAB RX {i} {original} {changed}")
    return "\n".join(log) + "\n"


class SampleContract(unittest.TestCase):
    def test_numeric_ranges_and_injection_names(self):
        for bad in ([], [{}], [STEP.record()] * 65, [{"name":"x", "temp":float("nan"), "rh":55}]):
            with self.assertRaises(ValueError):
                parse_steps(bad)
        for override in ({"fault":"x"}, {"name":"a\nb"}, {"temp":True}, {"rh":101}, {"temp":25.333}):
            with self.assertRaises(ValueError):
                parse_steps([{**STEP.record(), **override}])
        self.assertNotIn("user text", script([Step("user text", -40, 100)]))

    def test_datasheet_conversion_and_crc(self):
        self.assertEqual(checksum(bytes.fromhex("BEEF")), 0x92)
        self.assertEqual(physical_values(FRAME), (2000, 6000))
        self.assertEqual(physical_values(bytes.fromhex("165F1A872A51"))[0], -2971)
        self.assertTrue(valid_checksums(FRAME))
        for bit in range(48):
            changed = bytearray(FRAME)
            changed[bit // 8] ^= 1 << (bit % 8)
            self.assertFalse(valid_checksums(changed))

    def test_both_channels_must_match(self):
        for text, expected in ((NORMAL, "MEASURED"), (NORMAL.replace("6000", "6100"), "HUMIDITY"),
                               (NORMAL.replace("2000", "-2971"), "BYTE_ORDER"),
                               (NORMAL.replace("5F16", "165F"), "FRAME_MISMATCH"),
                               ("", "NO_OBSERVATION"), ("OK", "NO_OBSERVATION")):
            self.assertEqual(judge_step({"uart": text}, STEP, bus_trace())[1], expected)

    def test_correct_reading_cannot_override_short_wait(self):
        self.assertEqual(judge_step({"uart": NORMAL}, STEP, bus_trace(8299))[1], "EARLY_READ")
        self.assertEqual(judge_step({"uart": NORMAL}, STEP, bus_trace(8300))[0], "PASS")

    def test_busy_window_requires_independent_nack_evidence(self):
        slow = Step("slow", 20, 60, "max_delay")
        trace = "i2c1: LAB TX 136 136 100\ni2c1: LAB TX 253 253 120\ni2c1: LAB TX 137 139 1120\n"
        nack = trace + "0x45, but target is not registered\n"
        self.assertEqual(judge_step({"uart":"BUS_ERROR"}, slow, nack)[1], "EARLY_NACK")
        self.assertEqual(judge_step({"uart":"BUS_ERROR"}, slow, trace)[0], "BLOCKED")
        self.assertEqual(judge_step({"uart":NORMAL}, slow, nack)[1], "INVALID_AFTER_NACK")
        self.assertEqual(judge_step({"uart":NORMAL}, slow, bus_trace(8300))[0], "PASS")
        self.assertEqual(judge_step({"uart":NORMAL}, slow, bus_trace(8299))[0], "BLOCKED")

    def test_missing_or_unproven_evidence_blocks_a_pass(self):
        for trace in ("", bus_trace().split("i2c1: LAB RX 6")[0], bus_trace(10000, 3),
                      bus_trace().replace("253 253 120", "253 253 99")):
            self.assertEqual(judge_step({"uart":NORMAL}, STEP, trace)[0], "BLOCKED")
        self.assertEqual(judge_step({"uart":NORMAL}, Step("other", 22, 60), bus_trace())[0], "BLOCKED")

    def test_crc_injection_must_be_observed(self):
        step = Step("fault", 20, 60, "temp_crc")
        response = {"uart":"SAMPLE 5F161B872A51 CRC_ERROR"}
        self.assertEqual(judge_step(response, step, bus_trace())[0], "BLOCKED")
        self.assertEqual(judge_step(response, step, bus_trace(flip=3))[0], "PASS")
        self.assertEqual(judge_step({"uart":NORMAL.replace("161A", "161B")}, step,
                                    bus_trace(flip=3))[1], "BAD_CRC_ACCEPTED")

    def test_two_distinct_address_faults(self):
        busy = Step("read", 20, 60, "busy")
        absent = Step("write", 20, 60, "absent")
        nack = "0x45, but target is not registered\n"
        write = "i2c1: LAB TX 136 138 100\n"
        read = "i2c1: LAB TX 136 136 100\ni2c1: LAB TX 253 253 120\ni2c1: LAB TX 137 139 10120\n"
        for step, trace in [(busy, read), (absent, write)]:
            self.assertEqual(judge_step({"uart":"BUS_ERROR"}, step, trace)[0], "BLOCKED")
            self.assertEqual(judge_step({"uart":"BUS_ERROR"}, step, trace + nack)[0], "PASS")
        self.assertEqual(judge_step({"uart":"BUS_ERROR"}, busy, write + nack)[0], "BLOCKED")

    def test_preflight(self):
        self.assertEqual(check_bus(["oled=0x3c"], 3.3, 20, 10)["verdict"], "PASS")
        self.assertEqual(check_bus(["other=0x44"])["conflicts"][0]["address"], "0x44")
        for args in ((5, 20, 10), (3.3, 9.11, 8.3), (3.3, 20, 1)):
            self.assertEqual(check_bus([], *args)["verdict"], "FAIL")
        with self.assertRaises(ValueError):
            check_bus(["other=0x88"])

    def test_handoff_does_not_certify_an_empty_or_interrupted_stream(self):
        self.assertEqual(review(["READY", NORMAL], "file")["verdict"], "PASS")
        for lines in ([], ["READY"], ["READY", NORMAL, "READY"], ["incomplete"]):
            self.assertEqual(review(lines, "file")["verdict"], "BLOCKED")
        self.assertEqual(review(["READY"], "serial")["verdict"], "BLOCKED")
        self.assertEqual(review([NORMAL.replace("2000", "-2971")], "file")["verdict"], "FAIL")

    def test_recorded_frames_use_bytes_and_preserve_bad_crc(self):
        log = Path(__file__).resolve().parents[1] / "demo" / "recorded.uart"
        steps = recorded_steps(review_log(log))
        self.assertEqual(steps[0].temp, 20)
        self.assertEqual([s.expected_status for s in steps], ["OK", "CRC_ERROR", "OK", "OK"])
        self.assertEqual(steps[-1].raw, "6665C0872A51")
        self.assertEqual(parse_steps([s.record() for s in steps]), steps)
        with self.assertRaises(ValueError):
            recorded_steps(review([NORMAL, "BUS_ERROR"], "file"))

    def test_recording_requires_terminated_samples(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "capture.uart"
            path.write_bytes((NORMAL + "\r\n" + NORMAL).encode())
            data = review_log(path)
            self.assertEqual([r["verdict"] for r in data["rows"]], ["PASS", "BLOCKED"])
            with self.assertRaises(ValueError):
                recorded_steps(data)

    def test_compare_exit_respects_both_runs(self):
        base = {"variant":"before", "verdict":"FAIL"}
        self.assertEqual(exit_code([base, {"variant":"after", "verdict":"PASS"}]), 0)
        self.assertEqual(exit_code([base, {"variant":"after", "verdict":"FAIL"}]), 1)
        self.assertEqual(exit_code([base, {"variant":"after", "verdict":"BLOCKED"}]), 2)


class EvidenceRoundTrip(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.parent = Path(tmp.name)
        self.path = self.parent / "good" / "r01"
        self.path.mkdir(parents=True)
        for name, value in (("firmware.elf", b"fixture"), ("lab.repl", b"board"),
                            ("lab.resc", b"test"), ("01.uart", (NORMAL + "\n").encode()),
                            ("boot.uart", b"READY\n")):
            (self.path / name).write_bytes(value)
        self.log = "Script: LAB CASE 1\n" + bus_trace() + "Script: LAB FINISHED\n"
        (self.path / "renode.log").write_text(self.log, encoding="utf-8")

    def test_verdict_round_trip_and_changed_uart(self):
        root = self.parent
        (root / "good" / "firmware.elf").write_bytes(b"fixture")
        save_json(root / "scenario.json", [STEP.record()])
        result = evaluate(self.path, [STEP], PROCESS, "good", False)
        save_json(self.path / "evidence.json", result)
        batch = {"mode":"test", "images":{"good":sha(self.path / "firmware.elf")},
                 "scenario_sha256":sha(root / "scenario.json"), "rounds":1, "steps":1,
                 "board_sha256":sha(self.path / "lab.repl"), "entries":[]}
        save_json(root / "batch.json", batch)
        save_json(root / "result.json", {**batch,"entries":[summarize(result, 1)],"exit":0})
        self.assertEqual(check_run(root)["exit"], 0)
        (self.path / "01.uart").write_text(NORMAL.replace("2000","3000") + "\n")
        with self.assertRaises(ValueError):
            check_run(root)

    def test_incomplete_execution_never_passes(self):
        self.assertEqual(inspect_run(self.path, [STEP], PROCESS)["verdict"], "PASS")
        for field in ({"timeout":True}, {"exit":1}):
            self.assertEqual(inspect_run(self.path, [STEP], {**PROCESS, **field})["verdict"], "BLOCKED")
        for log in ("", self.log.split("FINISHED")[0], self.log + self.log, "[ERROR]\n" + self.log):
            (self.path / "renode.log").write_text(log)
            self.assertEqual(inspect_run(self.path, [STEP], PROCESS)["verdict"], "BLOCKED")

    def test_truncated_uart_and_elf(self):
        (self.path / "01.uart").write_text(NORMAL)
        self.assertEqual(inspect_run(self.path, [STEP], PROCESS)["verdict"], "BLOCKED")
        with self.assertRaises(ValueError):
            check_elf(self.path / "firmware.elf")

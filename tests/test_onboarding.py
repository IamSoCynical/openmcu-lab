"""Tests for doctor guidance, reserved names, cross-clock rebuild and clock diagnostics."""

import json
import subprocess
import sys
import tempfile
import unittest
import warnings
from pathlib import Path
from unittest.mock import patch

from openmcu.build import sha
from openmcu.doctor import collect, format_text
from openmcu.imports import input_path
from openmcu.project import project_from_snapshot
from openmcu.scenarios import ROOT
from openmcu.studio import can_rebuild_clock
from openmcu.wiring import check_wiring


def trace_line(cfgr, cr2=36):
    return (f"i2c1: LAB CFG 4 {cr2}\ni2c1: LAB CFG 28 {cr2 * 5}\ni2c1: LAB CFG 32 {cr2 + 1}\n"
            f"i2c1: LAB GPIO 8 2097152 4278190080 {cfgr} 1 {cr2}\ni2c1: LAB TX 10 1 100\n")


class OnboardingTests(unittest.TestCase):
    def test_reserved_names_without_deprecation(self):
        with warnings.catch_warnings():
            warnings.simplefilter("error", DeprecationWarning)
            for bad in ("COM1", "con.txt", "NUL.c", "LPT9", "a/PRN"):
                with self.assertRaises(ValueError):
                    input_path(bad)
            self.assertEqual(input_path("COM10/sht45.c").as_posix(), "COM10/sht45.c")
            self.assertEqual(input_path("console.c").name, "console.c")

    def test_doctor_guides_missing_tools_and_outputs_json(self):
        with patch("openmcu.doctor.find_renode", side_effect=FileNotFoundError("Missing renode")):
            report = collect()
        self.assertFalse(report["ready"])
        self.assertEqual(report["exit"], 2)
        text = format_text(report)
        self.assertIn("renode/releases/tag/v1.17.1", text)
        self.assertIn("RENODE", text)
        self.assertIn("doctor 复查", text)

        import os
        from openmcu.build import find_gcc, find_renode
        env = dict(os.environ)
        for key, finder in (("RENODE", find_renode), ("ARM_GCC", find_gcc)):
            if key not in env:
                with patch.dict(os.environ, {}, clear=False):
                    env[key] = str(finder())
        proc = subprocess.run([sys.executable, "lab.py", "doctor", "--json"], cwd=ROOT,
                              capture_output=True, text=True, timeout=60, env=env)
        payload = json.loads(proc.stdout)
        self.assertEqual(proc.returncode, 0 if payload["ready"] else 2, proc.stderr)
        self.assertIn("renode", payload)
        self.assertIn("cube_f1", payload)

    def test_can_rebuild_clock_rules(self):
        sensor = __import__("openmcu.devices", fromlist=["SHT45"]).SHT45
        ref = {"projects": {"project": {"sensor": "sht45"}}}
        self.assertTrue(can_rebuild_clock(ref, sensor, ["good"]))
        self.assertTrue(can_rebuild_clock(ref, sensor, ["project"]))
        self.assertFalse(can_rebuild_clock(ref, sensor, ["external"]))
        self.assertFalse(can_rebuild_clock({"projects": {}}, sensor, ["project"]))
        self.assertFalse(can_rebuild_clock({**ref, "signals": {"temp": "x"}}, sensor, ["project"]))

    def test_project_from_snapshot_reconstructs_paths(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "drv.c").write_text("int x;\n", encoding="utf-8")
            (root / "drv.h").write_text("int x;\n", encoding="utf-8")
            adapter = root / "openmcu_adapter.c"
            adapter.write_text("int y;\n", encoding="utf-8")
            manifest = {
                "sensor": "sht45", "transport": "register",
                "sources": ["drv.c"], "include_dirs": ["."], "defines": {"FOO": 1},
                "files": {"drv.c": sha(root / "drv.c"), "drv.h": sha(root / "drv.h")},
                "adapter_sha256": sha(adapter), "interface": "openmcu",
            }
            project = project_from_snapshot(root, manifest)
            self.assertEqual(project.sources, (Path("drv.c"),))
            self.assertEqual(project.headers, (Path("drv.h"),))
            self.assertEqual(project.adapter, adapter.resolve())
            self.assertEqual(project.defines, {"FOO": 1})

    def test_clock_profile_message_names_cfgr_and_clock(self):
        line = trace_line(0x0000040A)
        _, issue = check_wiring(line, {}, 36)
        self.assertEqual(issue[:2], ("BLOCKED", "CLOCK_PROFILE"))
        self.assertIn("CFGR=", issue[2])
        self.assertIn("72 MHz", issue[2])


if __name__ == "__main__":
    unittest.main()

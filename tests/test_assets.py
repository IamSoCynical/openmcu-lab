"""Offline tests for pinned upstream asset locking and verification."""

import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from openmcu import assets

MIT_TEXT = "MIT License\nPermission is hereby granted, free of charge...\n"


def run_git(repo, *args):
    proc = subprocess.run(["git", "-C", str(repo), "-c", "user.name=Test", "-c", "user.email=t@example.com",
                           *args], capture_output=True, text=True, check=True, timeout=30)
    return proc.stdout.strip()


class AssetLockTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="asset-test-")
        self.root = Path(self.tmp.name)
        self.cache = self.root / "cache"

    def tearDown(self):
        self.tmp.cleanup()

    def make_tree(self):
        src = self.root / "upstream"
        (src / "platforms" / "cpus").mkdir(parents=True)
        (src / "platforms" / "cpus" / "board.repl").write_text(
            'using "platforms/cpus/cpu.repl"\n'
            "sht45: I2C.SHT45 @ i2c1 0x44\n"
            "sysbus:\n    init:\n        ApplySVD @https://example.invalid/STM32.svd.gz\n", encoding="utf-8")
        (src / "platforms" / "cpus" / "cpu.repl").write_text("cpu: CPU.CortexM @ sysbus\n", encoding="utf-8")
        lic = src / "LICENSE"
        lic.write_text(MIT_TEXT, encoding="utf-8")
        return src, lic

    def test_local_pulls_using_sanitizes_and_locks(self):
        src, lic = self.make_tree()
        result = assets.fetch_local("board", src, ["platforms/cpus/board.repl"], lic, "MIT", self.cache)
        self.assertTrue(result["ok"])
        self.assertTrue(result["redistributable"])
        bundle = self.cache / "board"
        lock = json.loads((bundle / "assets.lock.json").read_text(encoding="utf-8"))
        paths = [f["upstream_path"] for f in lock["files"]]
        self.assertEqual(paths, ["platforms/cpus/board.repl", "platforms/cpus/cpu.repl"])
        board_entry = lock["files"][0]
        self.assertTrue(board_entry["sanitized"])
        self.assertNotEqual(board_entry["upstream_sha256"], board_entry["sha256"])
        stored = (bundle / "files/platforms/cpus/board.repl").read_text(encoding="utf-8")
        self.assertNotIn("        ApplySVD @", stored)
        self.assertIn("offline-lock removed remote ApplySVD", stored)

    def test_verify_detects_tampering_extra_files_and_remote_svd(self):
        src, lic = self.make_tree()
        assets.fetch_local("board", src, ["platforms/cpus/cpu.repl"], lic, "MIT", self.cache)
        bundle = self.cache / "board"
        cpu = bundle / "files/platforms/cpus/cpu.repl"
        cpu.write_bytes(cpu.read_bytes() + b"\n")
        with self.assertRaises(ValueError):
            assets.verify_asset(bundle)

        assets.fetch_local("board", src, ["platforms/cpus/board.repl"], lic, "MIT", self.cache)
        extra = bundle / "files/unlisted.txt"
        extra.write_text("x")
        with self.assertRaises(ValueError):
            assets.verify_asset(bundle)
        extra.unlink()

        # Even a forged lock hash cannot smuggle an active remote ApplySVD into a cached .repl.
        target = bundle / "files/platforms/cpus/board.repl"
        text = target.read_text(encoding="utf-8").replace("// [offline-lock removed remote ApplySVD] ", "")
        target.write_text(text, encoding="utf-8")
        lock_path = bundle / "assets.lock.json"
        lock = json.loads(lock_path.read_text(encoding="utf-8"))
        for item in lock["files"]:
            if item["local_path"].endswith("board.repl"):
                item["sha256"] = assets.sha_bytes(target.read_bytes())
                item["bytes"] = len(target.read_bytes())
        lock_path.write_text(json.dumps(lock), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "ApplySVD"):
            assets.verify_asset(bundle)

    def test_non_allowlisted_license_not_marked_redistributable_and_paths_safe(self):
        src, lic = self.make_tree()
        result = assets.fetch_local("vendor", src, ["platforms/cpus/cpu.repl"], lic, "Proprietary-VDK", self.cache)
        self.assertFalse(result["redistributable"])
        with self.assertRaises(ValueError):
            assets.clean_relpath("../escape.repl")
        for bad in ("..", "../x", "a/b", ""):
            with self.assertRaises(ValueError):
                assets.safe_name(bad)

    def test_git_source_reads_exact_commit_not_dirty_worktree(self):
        src, _ = self.make_tree()
        repo = self.root / "repo"
        repo.mkdir()
        run_git(repo, "init")
        (repo / "LICENSE").write_text(MIT_TEXT, encoding="utf-8")
        rel = "platforms/cpus/cpu.repl"
        (repo / rel).parent.mkdir(parents=True)
        (repo / rel).write_text("cpu: CPU.CortexM @ sysbus\n// pinned\n", encoding="utf-8")
        run_git(repo, "add", ".")
        run_git(repo, "commit", "-m", "pin")
        commit = run_git(repo, "rev-parse", "HEAD")
        (repo / rel).write_text("// dirty local edit\n", encoding="utf-8")
        result = assets.fetch_git("g", repo, [rel], "HEAD", "MIT", self.cache, license_path="LICENSE")
        self.assertEqual(result["resolved_commit"], commit)
        lock = json.loads((self.cache / "g" / "assets.lock.json").read_text(encoding="utf-8"))
        entry = lock["files"][0]
        self.assertEqual(entry["sha256"], entry["upstream_sha256"])
        cached = (self.cache / "g" / entry["local_path"]).read_text(encoding="utf-8")
        self.assertIn("// pinned", cached)

    def test_http_fetch_pins_tag_caches_blobs_and_refuses_branches(self):
        files = {
            "https://raw.githubusercontent.com/o/r/v1.0/boards/a.repl":
                b'using "cpus/b.repl"\nx: A @ sysbus\n',
            "https://raw.githubusercontent.com/o/r/v1.0/cpus/b.repl":
                b"cpu: CPU.CortexM @ sysbus\n",
            "https://raw.githubusercontent.com/o/r/v1.0/LICENSE":
                MIT_TEXT.encode(),
        }
        calls = []

        def fake_get(url):
            calls.append(url)
            return files[url]

        with self.assertRaises(ValueError):
            assets.fetch_http("h", "o/r", ["boards/a.repl"], "main", "MIT", self.cache, "LICENSE",
                              fetcher=fake_get)
        assets.fetch_http("h", "o/r", ["boards/a.repl"], "v1.0", "MIT", self.cache, "LICENSE",
                          fetcher=fake_get)
        self.assertEqual(len(calls), 3)
        self.assertTrue(all("/v1.0/" in url for url in calls))

    def test_cli_network_failure_returns_exit_2(self):
        lic = self.root / "LICENSE"
        lic.write_text(MIT_TEXT)
        with mock.patch.object(assets, "_http_get", side_effect=OSError("network unreachable")):
            code = assets.main(["add", "--name", "net", "--repo", "o/r", "--ref", "v1.0",
                                "--file", "boards/a.repl", "--spdx", "MIT",
                                "--license-path", "LICENSE", "--cache-dir", str(self.cache)])
        self.assertEqual(code, 2)


if __name__ == "__main__":
    unittest.main()

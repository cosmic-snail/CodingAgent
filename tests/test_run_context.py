"""Tests for reproducible experiment run metadata."""
import hashlib
import json
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path


REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "src"))

from run_context import (
    collect_run_metadata,
    file_sha256,
    make_run_id,
    write_run_metadata,
)


class RunContextTests(unittest.TestCase):
    def test_make_run_id_uses_utc_filesystem_safe_format(self):
        now = datetime(2026, 8, 9, 7, 5, 4, tzinfo=timezone.utc)
        self.assertEqual(make_run_id(now), "20260809T070504Z")

    def test_make_run_id_rejects_naive_datetimes(self):
        with self.assertRaisesRegex(ValueError, "timezone-aware"):
            make_run_id(datetime(2026, 8, 9, 7, 5, 4))

    def test_file_sha256_hashes_file_contents(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "sample.txt"
            path.write_text("abc", encoding="utf-8")
            self.assertEqual(
                file_sha256(path),
                "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad",
            )

    def test_collect_run_metadata_captures_inputs_and_environment(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            config_path = root / "config.yaml"
            tasks_path = root / "tasks.jsonl"
            config_path.write_text("model: test\n", encoding="utf-8")
            tasks_path.write_text('{"id": "task"}\n', encoding="utf-8")

            metadata = collect_run_metadata(
                run_id="run-1",
                config_path=config_path,
                tasks_path=tasks_path,
                compiler="cc",
                baseline_flags=["-O0"],
                strict_flags=["-Wall"],
                sanitizer_flags=["-fsanitize=address"],
            )

            self.assertEqual(metadata["run_id"], "run-1")
            self.assertTrue(metadata["created_at_utc"].endswith("Z"))
            self.assertEqual(metadata["config"]["path"], str(config_path))
            self.assertEqual(metadata["config"]["sha256"], hashlib.sha256(b"model: test\n").hexdigest())
            self.assertEqual(metadata["tasks"]["path"], str(tasks_path))
            self.assertTrue(metadata["git_commit"])
            self.assertTrue(metadata["compiler"]["path"])
            self.assertTrue(metadata["compiler"]["version"])
            self.assertEqual(metadata["baseline_flags"], ["-O0"])
            self.assertEqual(metadata["strict_flags"], ["-Wall"])
            self.assertEqual(metadata["sanitizer_flags"], ["-fsanitize=address"])

    def test_write_run_metadata_is_readable_and_never_overwrites(self):
        metadata = {"run_id": "run-1", "value": 1}
        with tempfile.TemporaryDirectory() as directory:
            run_dir = Path(directory) / "runs" / "run-1"
            output = write_run_metadata(run_dir, metadata)

            self.assertEqual(output, run_dir / "metadata.json")
            self.assertEqual(json.loads(output.read_text(encoding="utf-8")), metadata)
            self.assertTrue(output.read_text(encoding="utf-8").endswith("\n"))
            with self.assertRaises(FileExistsError):
                write_run_metadata(run_dir, {"run_id": "changed"})
            self.assertEqual(json.loads(output.read_text(encoding="utf-8")), metadata)


if __name__ == "__main__":
    unittest.main()

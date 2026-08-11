"""Tests for reproducible experiment run metadata."""
import hashlib
import json
import sys
import tempfile
import types
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch


REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "src"))

import run_context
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

    def test_make_run_id_converts_non_utc_datetimes(self):
        eastern = timezone(timedelta(hours=8))
        now = datetime(2026, 8, 9, 15, 5, 4, tzinfo=eastern)
        self.assertEqual(make_run_id(now), "20260809T070504Z")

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
                require_clean=False,
            )

            self.assertEqual(metadata["run_id"], "run-1")
            self.assertTrue(metadata["created_at_utc"].endswith("Z"))
            self.assertEqual(metadata["config"]["path"], str(config_path.resolve()))
            self.assertEqual(metadata["config"]["sha256"], hashlib.sha256(b"model: test\n").hexdigest())
            self.assertEqual(metadata["tasks"]["path"], str(tasks_path.resolve()))
            self.assertEqual(metadata["config_path"], str(config_path.resolve()))
            self.assertEqual(metadata["config_path_resolved"], str(config_path.resolve()))
            self.assertEqual(metadata["tasks_path"], str(tasks_path.resolve()))
            self.assertEqual(metadata["tasks_path_resolved"], str(tasks_path.resolve()))
            expected_commit = __import__("subprocess").check_output(
                ["git", "-C", str(REPO), "rev-parse", "HEAD"], text=True
            ).rstrip("\r\n")
            expected_status = __import__("subprocess").check_output(
                ["git", "-C", str(REPO), "status", "--porcelain=v1", "--untracked-files=all"],
                text=True,
            ).rstrip("\r\n")
            self.assertEqual(metadata["git_commit"], expected_commit)
            self.assertEqual(metadata["git_status_porcelain"], expected_status)
            self.assertEqual(metadata["git_dirty"], bool(expected_status))
            self.assertTrue(metadata["compiler"]["path"])
            self.assertTrue(metadata["compiler"]["version"])
            self.assertEqual(metadata["compiler_command"], "cc")
            self.assertEqual(metadata["compiler"]["path"], metadata["compiler_located_path"])
            self.assertEqual(metadata["compiler"]["version"], metadata["compiler_version_first_line"])
            self.assertTrue(Path(metadata["compiler_resolved_path"]).is_file())
            self.assertEqual(
                metadata["compiler_sha256"],
                file_sha256(Path(metadata["compiler_resolved_path"])),
            )
            self.assertTrue(metadata["compiler_version_output"])
            self.assertTrue(metadata["compiler_target"])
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

    def test_collect_run_metadata_uses_repo_relative_paths_and_defensive_flag_copies(self):
        baseline = ["-O0"]
        strict = ["-Wall"]
        sanitizer = ["-fsanitize=address"]
        config_path = REPO / "configs" / "qwen25coder7b.yaml"
        tasks_path = REPO / "data" / "general_c" / "tasks.jsonl"
        metadata = collect_run_metadata(
            "run-2", config_path, tasks_path, "cc", baseline, strict, sanitizer,
            require_clean=False,
        )
        baseline.append("-g")
        strict.append("-Wextra")
        sanitizer.append("-fsanitize=undefined")

        self.assertEqual(metadata["config_path"], "configs/qwen25coder7b.yaml")
        self.assertEqual(metadata["tasks_path"], "data/general_c/tasks.jsonl")
        self.assertEqual(metadata["config_path_resolved"], str(config_path.resolve()))
        self.assertEqual(metadata["tasks_path_resolved"], str(tasks_path.resolve()))
        self.assertEqual(
            metadata["config"]["sha256"],
            hashlib.sha256(config_path.read_bytes()).hexdigest(),
        )
        self.assertEqual(
            metadata["tasks"]["sha256"],
            hashlib.sha256(tasks_path.read_bytes()).hexdigest(),
        )
        self.assertEqual(metadata["baseline_flags"], ["-O0"])
        self.assertEqual(metadata["strict_flags"], ["-Wall"])
        self.assertEqual(metadata["sanitizer_flags"], ["-fsanitize=address"])

    def test_write_run_metadata_serialization_failure_leaves_no_residue_and_can_retry(self):
        with tempfile.TemporaryDirectory() as directory:
            run_dir = Path(directory) / "run-1"
            with self.assertRaises(TypeError):
                write_run_metadata(run_dir, {"bad": {"not-json"}})
            self.assertFalse((run_dir / "metadata.json").exists())
            self.assertEqual(list(run_dir.glob(".metadata.json.*")), [])

            output = write_run_metadata(run_dir, {"run_id": "retry"})
            self.assertEqual(json.loads(output.read_text(encoding="utf-8")), {"run_id": "retry"})

    def test_git_status_output_preserves_porcelain_status_columns(self):
        for raw, expected in ((" M file\n", " M file"), ("M  file\n", "M  file"), ("M  file", "M  file")):
            with self.subTest(raw=raw):
                with patch("run_context.subprocess.run", return_value=types.SimpleNamespace(stdout=raw)):
                    self.assertEqual(run_context._git_status_output(["git", "status"]), expected)

    def test_collect_run_metadata_rejects_dirty_state_by_default(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            config_path = root / "config.yaml"
            tasks_path = root / "tasks.jsonl"
            config_path.write_text("model: test\n", encoding="utf-8")
            tasks_path.write_text('{"id": "task"}\n', encoding="utf-8")
            with patch("run_context._git_status_output", return_value=" M file"):
                with self.assertRaisesRegex(RuntimeError, "dirty"):
                    collect_run_metadata(
                        "run-dirty", config_path, tasks_path, "cc", [], [], []
                    )

    def test_collect_run_metadata_can_record_exact_dirty_status_for_diagnostics(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            config_path = root / "config.yaml"
            tasks_path = root / "tasks.jsonl"
            config_path.write_text("model: test\n", encoding="utf-8")
            tasks_path.write_text('{"id": "task"}\n', encoding="utf-8")
            with patch("run_context._git_status_output", return_value="M  file"):
                metadata = collect_run_metadata(
                    "run-dirty", config_path, tasks_path, "cc", [], [], [], require_clean=False
                )
            self.assertTrue(metadata["git_dirty"])
            self.assertEqual(metadata["git_status_porcelain"], "M  file")

    def test_write_run_metadata_cleans_temp_file_after_publication_failure(self):
        with tempfile.TemporaryDirectory() as directory:
            run_dir = Path(directory) / "run-1"
            with patch("run_context.os.link", side_effect=OSError("link failed")):
                with self.assertRaisesRegex(OSError, "link failed"):
                    write_run_metadata(run_dir, {"run_id": "run-1"})
            self.assertFalse((run_dir / "metadata.json").exists())
            self.assertEqual(list(run_dir.glob(".metadata.json.*")), [])


if __name__ == "__main__":
    unittest.main()

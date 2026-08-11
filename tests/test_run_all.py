import os
import subprocess
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "run_all.sh"


class RunAllTests(unittest.TestCase):
    def _run(self, *arguments: str):
        with tempfile.TemporaryDirectory() as directory:
            project_root = Path(directory) / "disposable-project"
            project_root.mkdir()
            log = Path(directory) / "python.log"
            fake_python = Path(directory) / "python"
            fake_python.write_text(
                "#!/bin/sh\n"
                "printf '[' >> \"$RUN_ALL_TEST_LOG\"\n"
                "for argument in \"$@\"; do printf '<%s>' \"$argument\" >> \"$RUN_ALL_TEST_LOG\"; done\n"
                "printf ']\\n' >> \"$RUN_ALL_TEST_LOG\"\n",
                encoding="utf-8",
            )
            fake_python.chmod(0o755)
            environment = os.environ.copy()
            environment.update(
                {"PYTHON_BIN": str(fake_python), "RUN_ALL_TEST_LOG": str(log)}
            )
            completed = subprocess.run(
                [
                    "bash",
                    "-c",
                    'source "$1"; project_root="$2"; shift 2; run_pipeline "$project_root" "$@"',
                    "bash",
                    str(SCRIPT),
                    str(project_root),
                    *arguments,
                ],
                env=environment,
                text=True,
                capture_output=True,
                check=False,
            )
            calls = log.read_text(encoding="utf-8").splitlines() if log.exists() else []
            return completed, calls

    def test_default_mode_preserves_four_step_pipeline(self):
        completed, calls = self._run()
        self.assertEqual(completed.returncode, 0, completed.stderr)
        self.assertEqual(
            calls,
            [
                "[<src/generate.py>]",
                "[<src/compile_c.py>]",
                "[<src/run_tests.py>]",
                "[<src/evaluate.py>]",
            ],
        )

    def test_default_mode_forwards_generate_arguments_with_exact_boundaries(self):
        completed, calls = self._run(
            "--task", "c001_max_of", "--note", "value with spaces", "--force"
        )
        self.assertEqual(completed.returncode, 0, completed.stderr)
        self.assertEqual(
            calls,
            [
                "[<src/generate.py><--task><c001_max_of><--note><value with spaces><--force>]",
                "[<src/compile_c.py>]",
                "[<src/run_tests.py>]",
                "[<src/evaluate.py>]",
            ],
        )

    def test_quality_mode_runs_only_quality_and_versioned_aggregation(self):
        completed, calls = self._run("--quality", "--run-id", "baseline_v0_1_1")
        self.assertEqual(completed.returncode, 0, completed.stderr)
        self.assertEqual(
            calls,
            [
                "[<src/quality_c.py><--run-id><baseline_v0_1_1>]",
                "[<src/evaluate.py><--quality-run-id><baseline_v0_1_1>]",
            ],
        )

    def test_quality_mode_rejects_generate_arguments(self):
        completed, calls = self._run(
            "--quality", "--run-id", "quality_run", "--task", "c001_max_of"
        )
        self.assertNotEqual(completed.returncode, 0)
        self.assertIn("generate", completed.stderr)
        self.assertEqual(calls, [])

    def test_quality_mode_requires_run_id(self):
        completed, calls = self._run("--quality")
        self.assertNotEqual(completed.returncode, 0)
        self.assertIn("--run-id", completed.stderr)
        self.assertEqual(calls, [])

    def test_run_id_requires_quality_mode(self):
        completed, calls = self._run("--run-id", "unused")
        self.assertNotEqual(completed.returncode, 0)
        self.assertIn("--quality", completed.stderr)
        self.assertEqual(calls, [])

    def test_rejects_unknown_duplicate_and_unsafe_arguments(self):
        cases = (
            ("--quality", "--quality", "--run-id", "run1"),
            ("--quality", "--run-id", "run1", "--run-id", "run2"),
            ("--quality", "--run-id"),
            ("--quality", "--run-id", "../escape"),
            ("--quality", "--run-id", ".hidden"),
        )
        for arguments in cases:
            with self.subTest(arguments=arguments):
                completed, calls = self._run(*arguments)
                self.assertNotEqual(completed.returncode, 0)
                self.assertEqual(calls, [])

    def test_canonical_root_predicate_is_exact(self):
        command = (
            f"source {str(SCRIPT)!r}; "
            "is_frozen_canonical /Users/simon/CodingAgent; "
            "! is_frozen_canonical /Users/simon/CodingAgent-copy"
        )
        completed = subprocess.run(
            ["bash", "-c", command], text=True, capture_output=True, check=False
        )
        self.assertEqual(completed.returncode, 0, completed.stderr)

    def test_pipeline_refuses_canonical_root_before_running_python(self):
        command = (
            f"source {str(SCRIPT)!r}; "
            "run_pipeline /Users/simon/CodingAgent --quality --run-id safe_run"
        )
        completed = subprocess.run(
            ["bash", "-c", command], text=True, capture_output=True, check=False
        )
        self.assertEqual(completed.returncode, 2)
        self.assertIn("frozen canonical workspace", completed.stderr)


if __name__ == "__main__":
    unittest.main()

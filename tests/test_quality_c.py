"""Tests for the independent strict-warning and sanitizer assessment lane."""
import shutil
import sys
import tempfile
import unittest
import json
import subprocess
from pathlib import Path
from unittest.mock import patch


REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "src"))

from quality_c import (
    assess_task,
    compile_source,
    main,
    probe_sanitizer_support,
    run_sanitized_binary,
)


STRICT_FLAGS = ["-std=c11", "-O0", "-Wall", "-Wextra"]
SANITIZER_FLAGS = [
    "-std=c11",
    "-O1",
    "-g",
    "-fsanitize=address,undefined",
    "-fno-omit-frame-pointer",
]
RUNTIME_ENV = {
    "ASAN_OPTIONS": "detect_leaks=0:halt_on_error=1",
    "UBSAN_OPTIONS": "halt_on_error=1:print_stacktrace=1",
}


def compiler() -> str:
    located = shutil.which("cc") or shutil.which("gcc")
    if not located:
        raise unittest.SkipTest("no C compiler available")
    return located


class CompileSourceTests(unittest.TestCase):
    def test_warning_source_compiles_but_is_not_warning_free(self):
        with tempfile.TemporaryDirectory() as directory:
            result = compile_source(
                compiler(),
                "int main(void){ int unused; return 0; }",
                Path(directory) / "nested" / "strict_bin",
                STRICT_FLAGS,
            )

        self.assertTrue(result["compile_success"])
        self.assertEqual(result["returncode"], 0)
        self.assertFalse(result["warning_free"])
        self.assertTrue(result["diagnostics"])

    def test_clean_main_is_warning_free(self):
        with tempfile.TemporaryDirectory() as directory:
            result = compile_source(
                compiler(),
                "int main(void){ return 0; }",
                Path(directory) / "strict_bin",
                STRICT_FLAGS,
            )

        self.assertTrue(result["compile_success"])
        self.assertTrue(result["warning_free"])
        self.assertEqual(result["diagnostics"], "")


class SanitizerRunTests(unittest.TestCase):
    def require_sanitizers(self) -> str:
        cc = compiler()
        if not probe_sanitizer_support(cc, SANITIZER_FLAGS):
            self.skipTest("compiler does not support requested sanitizers")
        return cc

    def test_clean_sanitized_program_passes(self):
        cc = self.require_sanitizers()
        with tempfile.TemporaryDirectory() as directory:
            binary = Path(directory) / "clean_bin"
            compiled = compile_source(
                cc, "int main(void){ return 0; }", binary, SANITIZER_FLAGS
            )
            self.assertTrue(compiled["compile_success"])

            result = run_sanitized_binary(binary, 2, RUNTIME_ENV)

        self.assertEqual(result["verdict"], "pass")
        self.assertTrue(result["sanitizer_pass"])
        self.assertEqual(result["returncode"], 0)
        self.assertEqual(set(result), {
            "verdict", "sanitizer_pass", "returncode", "stdout", "stderr"
        })

    def test_signed_overflow_is_a_sanitizer_finding(self):
        cc = self.require_sanitizers()
        source = (
            "int main(void){ volatile int x = 2147483647; "
            "x += 1; return x == 0; }"
        )
        with tempfile.TemporaryDirectory() as directory:
            binary = Path(directory) / "overflow_bin"
            compiled = compile_source(cc, source, binary, SANITIZER_FLAGS)
            self.assertTrue(compiled["compile_success"])

            result = run_sanitized_binary(binary, 2, RUNTIME_ENV)

        self.assertEqual(result["verdict"], "sanitizer_finding")
        self.assertFalse(result["sanitizer_pass"])
        self.assertIn("runtime error:", result["stderr"])

    def test_timeout_has_stable_schema(self):
        with tempfile.TemporaryDirectory() as directory:
            binary = Path(directory) / "loop_bin"
            compiled = compile_source(
                compiler(),
                "int main(void){ for (;;) {} }",
                binary,
                ["-std=c11", "-O0"],
            )
            self.assertTrue(compiled["compile_success"])

            result = run_sanitized_binary(binary, 0.05, RUNTIME_ENV)

        self.assertEqual(result["verdict"], "timeout")
        self.assertFalse(result["sanitizer_pass"])
        self.assertIsNone(result["returncode"])
        self.assertEqual(set(result), {
            "verdict", "sanitizer_pass", "returncode", "stdout", "stderr"
        })

    def test_finding_detection_uses_full_output_before_storage_is_bounded(self):
        completed = subprocess.CompletedProcess(
            args=["sanitizer_bin"],
            returncode=0,
            stdout="x" * 5000 + " runtime error: signed integer overflow",
            stderr="",
        )
        with patch("quality_c.subprocess.run", return_value=completed):
            result = run_sanitized_binary(Path("sanitizer_bin"), 1, {})

        self.assertEqual(result["verdict"], "sanitizer_finding")
        self.assertFalse(result["sanitizer_pass"])
        self.assertLessEqual(len(result["stdout"]), 4000)

    def test_invalid_utf8_output_is_replaced_without_aborting(self):
        source = """#include <stdio.h>
int main(void) {
    unsigned char invalid = 0xff;
    fwrite(&invalid, 1, 1, stdout);
    fwrite(&invalid, 1, 1, stderr);
    return 0;
}
"""
        with tempfile.TemporaryDirectory() as directory:
            binary = Path(directory) / "invalid_utf8_bin"
            compiled = compile_source(
                compiler(), source, binary, ["-std=c11", "-O0"]
            )
            self.assertTrue(compiled["compile_success"])

            result = run_sanitized_binary(binary, 2, {})

        self.assertEqual(result["verdict"], "pass")
        self.assertTrue(result["sanitizer_pass"])
        self.assertIn("\ufffd", result["stdout"])
        self.assertIn("\ufffd", result["stderr"])
        self.assertLessEqual(len(result["stdout"]), 4000)
        self.assertLessEqual(len(result["stderr"]), 4000)


class AssessTaskTests(unittest.TestCase):
    def sample_task(self) -> dict:
        return {
            "id": "sample",
            "result_format": "%d",
            "tests": [{"call": "answer()", "expected": "42"}],
        }

    def test_assessment_is_nested_exclusive_and_does_not_change_generated_code(self):
        cc = compiler()
        task = self.sample_task()
        code = "int answer(void) { return 42; }\n"
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            generated = root / "generated" / "sample" / "code.c"
            generated.parent.mkdir(parents=True)
            generated.write_text(code, encoding="utf-8")
            output = root / "run" / "quality" / "sample"

            result = assess_task(
                task=task,
                code=generated.read_text(encoding="utf-8"),
                task_dir=output,
                compiler=cc,
                strict_flags=STRICT_FLAGS,
                sanitizer_flags=SANITIZER_FLAGS,
                sanitizer_supported=probe_sanitizer_support(cc, SANITIZER_FLAGS),
                timeout_s=2,
                runtime_env=RUNTIME_ENV,
            )

            self.assertEqual(generated.read_text(encoding="utf-8"), code)
            self.assertEqual(result["task_id"], "sample")
            self.assertEqual(result["warning_free"], result["strict"]["warning_free"])
            self.assertIn("compile", result["sanitizer"])
            self.assertIn("run", result["sanitizer"])
            with self.assertRaises(FileExistsError):
                assess_task(
                    task, code, output, cc, STRICT_FLAGS, SANITIZER_FLAGS,
                    False, 2, RUNTIME_ENV,
                )

    def test_unsupported_sanitizer_has_full_compile_and_run_results(self):
        with tempfile.TemporaryDirectory() as directory:
            result = assess_task(
                self.sample_task(),
                "int answer(void) { return 42; }\n",
                Path(directory) / "sample",
                compiler(),
                STRICT_FLAGS,
                SANITIZER_FLAGS,
                False,
                2,
                RUNTIME_ENV,
            )

        expected_run = {
            "verdict": "sanitizer_unsupported",
            "sanitizer_pass": False,
            "returncode": None,
            "stdout": "",
            "stderr": "",
        }
        self.assertEqual(result["verdict"], "sanitizer_unsupported")
        self.assertEqual(result["sanitizer"]["run"], expected_run)
        self.assertEqual(
            result["sanitizer"]["compile"]["verdict"],
            "sanitizer_unsupported",
        )

    def test_sanitizer_compile_failure_has_full_run_result(self):
        with tempfile.TemporaryDirectory() as directory:
            result = assess_task(
                self.sample_task(),
                "int answer(void) { return 42; }\n",
                Path(directory) / "sample",
                compiler(),
                STRICT_FLAGS,
                ["-this-is-not-a-real-compiler-flag"],
                True,
                2,
                RUNTIME_ENV,
            )

        sanitizer_compile = result["sanitizer"]["compile"]
        sanitizer_run = result["sanitizer"]["run"]
        self.assertFalse(sanitizer_compile["compile_success"])
        self.assertEqual(result["verdict"], "sanitizer_compile_error")
        self.assertEqual(sanitizer_run, {
            "verdict": "sanitizer_compile_error",
            "sanitizer_pass": False,
            "returncode": sanitizer_compile["returncode"],
            "stdout": "",
            "stderr": sanitizer_compile["diagnostics"],
        })


class CliTests(unittest.TestCase):
    def write_fixture(self, root: Path) -> Path:
        config_path = root / "config.yaml"
        config_path.write_text(
            """pipeline:
  tasks_file: tasks.jsonl
  generated_dir: generated
  results_dir: results
  compile_flags: [-std=c11, -O0]
  test_timeout_seconds: 1
quality:
  strict_flags: [-std=c11, -O0, -Wall, -Wextra]
  sanitizer_flags: [-std=c11, -fsanitize=address,undefined]
  runtime_env:
    ASAN_OPTIONS: detect_leaks=0:halt_on_error=1
    UBSAN_OPTIONS: halt_on_error=1:print_stacktrace=1
""",
            encoding="utf-8",
        )
        task = {
            "id": "missing",
            "category": "basic",
            "language": "c",
            "title": "Missing generation",
            "description": "Used to exercise missing generated code handling.",
            "signature": "int answer(void)",
            "result_format": "%d",
            "tests": [{"call": "answer()", "expected": "42"}],
        }
        (root / "tasks.jsonl").write_text(
            json.dumps(task) + "\n", encoding="utf-8"
        )
        return config_path

    def test_cli_records_missing_generation_without_touching_baseline_summary(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            config_path = self.write_fixture(root)
            baseline = root / "results" / "summary.json"
            baseline.parent.mkdir(parents=True)
            baseline.write_text('{"baseline": true}\n', encoding="utf-8")
            metadata = {"run_id": "run-1"}
            with (
                patch("quality_c.REPO", root),
                patch("quality_c.probe_sanitizer_support", return_value=False),
                patch("quality_c.collect_run_metadata", return_value=metadata),
            ):
                exit_code = main(["--config", str(config_path), "--run-id", "run-1"])

            run_dir = root / "results" / "runs" / "run-1"
            recorded_metadata = json.loads(
                (run_dir / "metadata.json").read_text(encoding="utf-8")
            )
            summary_path = run_dir / "quality_summary.json"
            summary = json.loads(summary_path.read_text(encoding="utf-8"))

            self.assertEqual(exit_code, 0)
            self.assertFalse(recorded_metadata["sanitizer_supported"])
            self.assertEqual(summary, {
                "run_id": "run-1",
                "tasks": [{
                    "task_id": "missing",
                    "warning_free": False,
                    "sanitizer_pass": False,
                    "verdict": "no_generation",
                }],
            })
            self.assertTrue(summary_path.read_text(encoding="utf-8").endswith("\n"))
            self.assertEqual(baseline.read_text(encoding="utf-8"), '{"baseline": true}\n')
            self.assertFalse((root / "generated" / "missing").exists())

    def test_cli_refuses_an_existing_run_directory(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            config_path = self.write_fixture(root)
            run_dir = root / "results" / "runs" / "duplicate"
            run_dir.mkdir(parents=True)
            marker = run_dir / "keep.txt"
            marker.write_text("unchanged", encoding="utf-8")

            with (
                patch("quality_c.REPO", root),
                patch("quality_c.collect_run_metadata") as collect,
            ):
                exit_code = main([
                    "--config", str(config_path), "--run-id", "duplicate"
                ])

            self.assertNotEqual(exit_code, 0)
            collect.assert_not_called()
            self.assertEqual(marker.read_text(encoding="utf-8"), "unchanged")

    def test_cli_assessed_and_missing_rows_use_identical_summary_keys(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            config_path = self.write_fixture(root)
            original_task = json.loads(
                (root / "tasks.jsonl").read_text(encoding="utf-8")
            )
            assessed_task = {**original_task, "id": "assessed"}
            (root / "tasks.jsonl").write_text(
                json.dumps(assessed_task) + "\n" + json.dumps(original_task) + "\n",
                encoding="utf-8",
            )
            code_path = root / "generated" / "assessed" / "code.c"
            code_path.parent.mkdir(parents=True)
            code_path.write_text("int answer(void) { return 42; }\n", encoding="utf-8")
            with (
                patch("quality_c.REPO", root),
                patch("quality_c.probe_sanitizer_support", return_value=False),
                patch(
                    "quality_c.collect_run_metadata", return_value={"run_id": "run-2"}
                ),
            ):
                exit_code = main([
                    "--config", str(config_path), "--run-id", "run-2"
                ])

            summary = json.loads(
                (root / "results" / "runs" / "run-2" / "quality_summary.json")
                .read_text(encoding="utf-8")
            )
            expected_keys = {
                "task_id", "warning_free", "sanitizer_pass", "verdict"
            }
            self.assertEqual(exit_code, 0)
            self.assertEqual(len(summary["tasks"]), 2)
            self.assertTrue(all(set(row) == expected_keys for row in summary["tasks"]))
            self.assertEqual(summary["tasks"][0]["verdict"], "sanitizer_unsupported")
            self.assertEqual(summary["tasks"][1]["verdict"], "no_generation")


if __name__ == "__main__":
    unittest.main()

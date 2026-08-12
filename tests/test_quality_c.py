"""Tests for the independent strict-warning and sanitizer assessment lane."""
import shutil
import sys
import tempfile
import unittest
import json
import hashlib
import os
import shlex
import signal
import time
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
import quality_c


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

    def test_compiler_diagnostics_are_streamed_and_bounded(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            fake_compiler = root / "fake-cc"
            fake_compiler.write_text(
                "#!/bin/sh\nhead -c 100000 /dev/zero | tr '\\0' x >&2\nexit 1\n",
                encoding="utf-8",
            )
            fake_compiler.chmod(0o755)

            result = compile_source(
                str(fake_compiler),
                "int main(void){ return 0; }",
                root / "binary",
                [],
            )

        self.assertFalse(result["compile_success"])
        self.assertLessEqual(len(result["diagnostics"]), 4000)
        self.assertTrue(result["diagnostics_truncated"])

    def test_combined_compiler_streams_report_diagnostic_truncation(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            fake_compiler = root / "fake-cc"
            fake_compiler.write_text(
                "#!/bin/sh\n"
                "head -c 3000 /dev/zero | tr '\\0' o\n"
                "head -c 3000 /dev/zero | tr '\\0' e >&2\n"
                "exit 1\n",
                encoding="utf-8",
            )
            fake_compiler.chmod(0o755)

            result = compile_source(
                str(fake_compiler),
                "int main(void){ return 0; }",
                root / "binary",
                [],
            )

        self.assertEqual(len(result["diagnostics"]), 4000)
        self.assertTrue(result["diagnostics_truncated"])


class SanitizerRunTests(unittest.TestCase):
    RESULT_KEYS = {
        "verdict",
        "sanitizer_pass",
        "returncode",
        "stdout",
        "stderr",
        "finding_reason",
        "evidence",
        "stdout_truncated",
        "stderr_truncated",
    }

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
        self.assertEqual(set(result), self.RESULT_KEYS)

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
        self.assertEqual(set(result), self.RESULT_KEYS)

    def test_finding_detection_uses_stderr_beyond_storage_bound(self):
        source = """#include <stdio.h>
int main(void) {
    for (int i = 0; i < 5000; ++i) fputc('x', stderr);
    fputs("runtime error: signed integer overflow", stderr);
    return 0;
}
"""
        with tempfile.TemporaryDirectory() as directory:
            binary = Path(directory) / "late_marker_bin"
            compiled = compile_source(compiler(), source, binary, ["-std=c11"])
            self.assertTrue(compiled["compile_success"])
            result = run_sanitized_binary(binary, 2, {})

        self.assertEqual(result["verdict"], "sanitizer_finding")
        self.assertFalse(result["sanitizer_pass"])
        self.assertEqual(result["finding_reason"], "undefined_behavior_sanitizer")
        self.assertIn("runtime error:", result["evidence"])
        self.assertTrue(result["stderr_truncated"])
        self.assertLessEqual(len(result["stderr"]), 4000)

    def test_marker_free_nonzero_exit_is_runtime_error(self):
        with tempfile.TemporaryDirectory() as directory:
            binary = Path(directory) / "nonzero_bin"
            compiled = compile_source(
                compiler(), "int main(void){ return 7; }", binary, ["-std=c11"]
            )
            self.assertTrue(compiled["compile_success"])
            result = run_sanitized_binary(binary, 2, {})

        self.assertEqual(result["verdict"], "runtime_error")
        self.assertFalse(result["sanitizer_pass"])
        self.assertEqual(result["returncode"], 7)
        self.assertEqual(result["finding_reason"], "nonzero_exit")
        self.assertEqual(result["evidence"], "")

    def test_sanitizer_marker_on_stdout_is_not_a_finding(self):
        source = """#include <stdio.h>
int main(void) { fputs("AddressSanitizer", stdout); return 0; }
"""
        with tempfile.TemporaryDirectory() as directory:
            binary = Path(directory) / "stdout_marker_bin"
            compiled = compile_source(compiler(), source, binary, ["-std=c11"])
            self.assertTrue(compiled["compile_success"])
            result = run_sanitized_binary(binary, 2, {})

        self.assertEqual(result["verdict"], "pass")
        self.assertTrue(result["sanitizer_pass"])
        self.assertIsNone(result["finding_reason"])
        self.assertEqual(result["evidence"], "")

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

    @unittest.skipUnless(os.name == "posix", "process-group test requires POSIX")
    def test_timeout_terminates_descendant_processes(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            pid_path = root / "child.pid"
            source = f"""#include <fcntl.h>
#include <stdio.h>
#include <unistd.h>
int main(void) {{
    pid_t child = fork();
    if (child < 0) return 2;
    if (child == 0) {{
        int devnull = open("/dev/null", O_WRONLY);
        if (devnull >= 0) {{ dup2(devnull, 1); dup2(devnull, 2); }}
        for (;;) pause();
    }}
    FILE *out = fopen({json.dumps(str(pid_path))}, "w");
    if (!out) return 3;
    fprintf(out, "%ld\\n", (long)child);
    fclose(out);
    for (;;) pause();
}}
"""
            binary = root / "fork_bin"
            compiled = compile_source(compiler(), source, binary, ["-std=c11"])
            self.assertTrue(compiled["compile_success"])
            child_pid = None
            try:
                result = run_sanitized_binary(binary, 1.0, {})
                for _ in range(50):
                    if pid_path.exists():
                        child_pid = int(pid_path.read_text(encoding="utf-8"))
                        break
                    time.sleep(0.01)
                self.assertIsNotNone(child_pid)
                alive = True
                for _ in range(50):
                    try:
                        os.kill(child_pid, 0)
                    except ProcessLookupError:
                        alive = False
                        break
                    time.sleep(0.01)
                self.assertEqual(result["verdict"], "timeout")
                self.assertFalse(alive, "descendant survived timeout cleanup")
            finally:
                if child_pid is not None:
                    try:
                        os.kill(child_pid, signal.SIGKILL)
                    except ProcessLookupError:
                        pass

    @unittest.skipUnless(os.name == "posix", "process-group test requires POSIX")
    def test_successful_parent_exit_still_terminates_descendants(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            pid_path = root / "child.pid"
            source = f"""#include <fcntl.h>
#include <stdio.h>
#include <unistd.h>
int main(void) {{
    pid_t child = fork();
    if (child < 0) return 2;
    if (child == 0) {{
        int devnull = open("/dev/null", O_WRONLY);
        if (devnull >= 0) {{
            dup2(devnull, STDOUT_FILENO);
            dup2(devnull, STDERR_FILENO);
            close(devnull);
        }} else {{
            close(STDOUT_FILENO);
            close(STDERR_FILENO);
        }}
        for (;;) pause();
    }}
    FILE *out = fopen({json.dumps(str(pid_path))}, "w");
    if (!out) return 3;
    fprintf(out, "%ld\\n", (long)child);
    fclose(out);
    return 0;
}}
"""
            binary = root / "successful_parent_bin"
            compiled = compile_source(compiler(), source, binary, ["-std=c11"])
            self.assertTrue(compiled["compile_success"])
            child_pid = None
            try:
                result = run_sanitized_binary(binary, 2, {})
                for _ in range(50):
                    if pid_path.exists():
                        child_pid = int(pid_path.read_text(encoding="utf-8"))
                        break
                    time.sleep(0.01)
                self.assertIsNotNone(child_pid)
                alive = True
                for _ in range(50):
                    try:
                        os.kill(child_pid, 0)
                    except ProcessLookupError:
                        alive = False
                        break
                    time.sleep(0.01)
                self.assertEqual(result["verdict"], "pass")
                self.assertTrue(result["sanitizer_pass"])
                self.assertFalse(alive, "descendant survived successful parent exit")
            finally:
                if child_pid is not None:
                    try:
                        os.kill(child_pid, signal.SIGKILL)
                    except ProcessLookupError:
                        pass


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
            "finding_reason": None,
            "evidence": "",
            "stdout_truncated": False,
            "stderr_truncated": False,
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
            "finding_reason": "compile_error",
            "evidence": "",
            "stdout_truncated": False,
            "stderr_truncated": sanitizer_compile["diagnostics_truncated"],
        })

    def test_sanitizer_compile_timeout_propagates_through_assessment(self):
        strict_pass = {
            "compile_success": True,
            "returncode": 0,
            "warning_free": True,
            "diagnostics": "",
            "diagnostics_truncated": False,
            "verdict": "pass",
        }
        compile_timeout = {
            "compile_success": False,
            "returncode": None,
            "warning_free": False,
            "diagnostics": "compiler timed out",
            "diagnostics_truncated": False,
            "verdict": "timeout",
        }
        with tempfile.TemporaryDirectory() as directory:
            with (
                patch("quality_c.compile_object", return_value=strict_pass),
                patch("quality_c.compile_source", return_value=compile_timeout),
            ):
                result = assess_task(
                    self.sample_task(),
                    "int answer(void) { return 42; }\n",
                    Path(directory) / "sample",
                    compiler(),
                    STRICT_FLAGS,
                    SANITIZER_FLAGS,
                    True,
                    2,
                    RUNTIME_ENV,
                )

        self.assertEqual(result["strict_verdict"], "pass")
        self.assertEqual(result["sanitizer_verdict"], "sanitizer_compile_timeout")
        self.assertEqual(result["verdict"], "sanitizer_compile_timeout")
        self.assertEqual(result["findings"], ["sanitizer_compile_timeout"])
        self.assertEqual(
            result["sanitizer"]["run"]["verdict"],
            "sanitizer_compile_timeout",
        )
        self.assertEqual(
            result["sanitizer"]["run"]["finding_reason"], "compile_timeout"
        )

    def test_strict_warning_measurement_excludes_warning_producing_harness(self):
        task = {
            "id": "array",
            "result_format": "%d",
            "tests": [{"call": "array_sum((int[]){}, 0)", "expected": "0"}],
        }
        code = "int array_sum(int arr[], int n) { (void)arr; return n; }\n"
        with tempfile.TemporaryDirectory() as directory:
            result = assess_task(
                task,
                code,
                Path(directory) / "array",
                compiler(),
                ["-std=c11", "-O0", "-Wall", "-Wextra", "-Wpedantic"],
                SANITIZER_FLAGS,
                False,
                2,
                RUNTIME_ENV,
            )

        self.assertTrue(result["warning_free"])
        self.assertEqual(result["strict_verdict"], "pass")
        self.assertEqual(result["sanitizer_verdict"], "sanitizer_unsupported")
        self.assertEqual(result["verdict"], "sanitizer_unsupported")
        self.assertEqual(result["findings"], ["sanitizer_unsupported"])

    def test_strict_warning_is_preserved_in_overall_assessment(self):
        code = "int answer(void) { int unused; return 42; }\n"
        with tempfile.TemporaryDirectory() as directory:
            result = assess_task(
                self.sample_task(),
                code,
                Path(directory) / "sample",
                compiler(),
                STRICT_FLAGS,
                SANITIZER_FLAGS,
                False,
                2,
                RUNTIME_ENV,
            )

        self.assertFalse(result["warning_free"])
        self.assertEqual(result["strict_verdict"], "strict_warning_finding")
        self.assertEqual(result["verdict"], "strict_warning_finding")
        self.assertIn("strict_warning_finding", result["findings"])

    def test_source_snapshot_and_hash_are_recorded(self):
        code = "int answer(void) { return 42; }\n"
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            generated = root / "generated" / "sample" / "code.c"
            generated.parent.mkdir(parents=True)
            generated.write_text(code, encoding="utf-8")
            output = root / "quality" / "sample"
            result = assess_task(
                self.sample_task(),
                code,
                output,
                compiler(),
                STRICT_FLAGS,
                SANITIZER_FLAGS,
                False,
                2,
                RUNTIME_ENV,
                source_path=generated,
            )

            expected_hash = hashlib.sha256(code.encode("utf-8")).hexdigest()
            self.assertEqual(result["source_sha256"], expected_hash)
            self.assertEqual(result["source_sha256_after"], expected_hash)
            self.assertTrue(result["source_integrity"])
            self.assertEqual(
                (output / "source_snapshot.c").read_text(encoding="utf-8"), code
            )

    def test_generated_source_mutation_aborts_assessment(self):
        code = "int answer(void) { return 42; }\n"
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            generated = root / "generated" / "sample" / "code.c"
            generated.parent.mkdir(parents=True)
            generated.write_text(code, encoding="utf-8")
            wrapper = root / "mutating-cc"
            wrapper.write_text(
                "#!/bin/sh\n"
                + shlex.quote(compiler())
                + " \"$@\"\nstatus=$?\nprintf mutated > "
                + shlex.quote(str(generated))
                + "\nexit $status\n",
                encoding="utf-8",
            )
            wrapper.chmod(0o755)

            with self.assertRaisesRegex(RuntimeError, "generated source mutated"):
                assess_task(
                    self.sample_task(),
                    code,
                    root / "quality" / "sample",
                    str(wrapper),
                    STRICT_FLAGS,
                    SANITIZER_FLAGS,
                    False,
                    2,
                    RUNTIME_ENV,
                    source_path=generated,
                )


class ProbeTests(unittest.TestCase):
    def test_macos_omits_nproc_limit_that_breaks_apple_clang_spawn(self):
        with patch.object(quality_c.sys, "platform", "darwin"):
            limit_ids = {resource_id for resource_id, _value in quality_c._resource_specs(timeout_s=2)}
        self.assertNotIn(quality_c.resource.RLIMIT_NPROC, limit_ids)

    def test_structured_probe_records_build_run_and_execution_protections(self):
        result = quality_c.probe_sanitizer(
            compiler(), SANITIZER_FLAGS, RUNTIME_ENV, timeout_s=2
        )

        self.assertEqual(
            set(result),
            {"supported", "verdict", "compile", "run", "execution_protections"},
        )
        self.assertIsInstance(result["supported"], bool)
        self.assertIn("compile_success", result["compile"])
        self.assertEqual(set(result["run"]), SanitizerRunTests.RESULT_KEYS)
        self.assertIn("resource_limits", result["execution_protections"])
        limitation = result["execution_protections"]["limitation"]
        self.assertIn("independent isolation project", limitation)
        self.assertNotIn("Task 9", limitation)
        self.assertEqual(
            probe_sanitizer_support(compiler(), SANITIZER_FLAGS),
            quality_c.probe_sanitizer(
                compiler(), SANITIZER_FLAGS, {}, timeout_s=5
            )["supported"],
        )

    def test_structured_probe_preserves_compile_timeout(self):
        compile_timeout = {
            "compile_success": False,
            "returncode": None,
            "warning_free": False,
            "diagnostics": "compiler timed out",
            "diagnostics_truncated": False,
            "verdict": "timeout",
        }
        with patch("quality_c.compile_source", return_value=compile_timeout):
            result = quality_c.probe_sanitizer(
                compiler(), SANITIZER_FLAGS, RUNTIME_ENV, timeout_s=2
            )

        self.assertFalse(result["supported"])
        self.assertEqual(result["verdict"], "sanitizer_compile_timeout")
        self.assertEqual(result["run"]["verdict"], "sanitizer_compile_timeout")
        self.assertEqual(result["run"]["finding_reason"], "compile_timeout")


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
                patch(
                    "quality_c.probe_sanitizer",
                    return_value={
                        "supported": False,
                        "verdict": "sanitizer_unsupported",
                        "compile": {},
                        "run": {},
                        "execution_protections": {},
                    },
                ),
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
            self.assertEqual(
                recorded_metadata["sanitizer_probe"]["verdict"],
                "sanitizer_unsupported",
            )
            self.assertEqual(summary, {
                "run_id": "run-1",
                "tasks": [{
                    "task_id": "missing",
                    "warning_free": False,
                    "sanitizer_pass": False,
                    "strict_verdict": "no_generation",
                    "sanitizer_verdict": "no_generation",
                    "verdict": "no_generation",
                    "findings": ["no_generation"],
                }],
            })
            self.assertEqual(
                json.loads((run_dir / "status.json").read_text(encoding="utf-8"))["status"],
                "complete",
            )
            self.assertEqual(list((run_dir.parent).glob(".run-1.staging-*")), [])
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
                patch(
                    "quality_c.probe_sanitizer",
                    return_value={
                        "supported": False,
                        "verdict": "sanitizer_unsupported",
                        "compile": {},
                        "run": {},
                        "execution_protections": {},
                    },
                ),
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
                "task_id",
                "warning_free",
                "sanitizer_pass",
                "strict_verdict",
                "sanitizer_verdict",
                "verdict",
                "findings",
            }
            self.assertEqual(exit_code, 0)
            self.assertEqual(len(summary["tasks"]), 2)
            self.assertTrue(all(set(row) == expected_keys for row in summary["tasks"]))
            self.assertEqual(summary["tasks"][0]["verdict"], "sanitizer_unsupported")
            self.assertEqual(summary["tasks"][1]["verdict"], "no_generation")

    def test_run_id_rejects_traversal_and_non_components(self):
        for run_id in (
            "../escape",
            "a/b",
            "/absolute",
            ".",
            "..",
            ".hidden",
            "with space",
            "",
        ):
            with self.subTest(run_id=run_id):
                with self.assertRaises(ValueError):
                    quality_c.validate_run_id(run_id)
        self.assertEqual(quality_c.validate_run_id("safe_Run-123"), "safe_Run-123")

    def test_failure_after_a_task_leaves_failed_staging_and_no_final_run(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            config_path = self.write_fixture(root)
            task = json.loads((root / "tasks.jsonl").read_text(encoding="utf-8"))
            second = {**task, "id": "second"}
            (root / "tasks.jsonl").write_text(
                json.dumps(task) + "\n" + json.dumps(second) + "\n",
                encoding="utf-8",
            )
            for task_id in ("missing", "second"):
                code_path = root / "generated" / task_id / "code.c"
                code_path.parent.mkdir(parents=True)
                code_path.write_text(
                    "int answer(void) { return 42; }\n", encoding="utf-8"
                )
            first_result = {
                "task_id": "missing",
                "warning_free": True,
                "sanitizer_pass": False,
                "strict_verdict": "pass",
                "sanitizer_verdict": "sanitizer_unsupported",
                "verdict": "sanitizer_unsupported",
                "findings": ["sanitizer_unsupported"],
            }
            with (
                patch("quality_c.REPO", root),
                patch(
                    "quality_c.probe_sanitizer",
                    return_value={
                        "supported": False,
                        "verdict": "sanitizer_unsupported",
                        "compile": {},
                        "run": {},
                        "execution_protections": {},
                    },
                ),
                patch(
                    "quality_c.collect_run_metadata",
                    return_value={"run_id": "failed-run"},
                ),
                patch(
                    "quality_c.assess_task",
                    side_effect=[first_result, RuntimeError("task exploded")],
                ),
            ):
                exit_code = main([
                    "--config", str(config_path), "--run-id", "failed-run"
                ])

            runs_dir = root / "results" / "runs"
            self.assertNotEqual(exit_code, 0)
            self.assertFalse((runs_dir / "failed-run").exists())
            staging = list(runs_dir.glob(".failed-run.staging-*"))
            self.assertEqual(len(staging), 1)
            status = json.loads(
                (staging[0] / "status.json").read_text(encoding="utf-8")
            )
            self.assertEqual(status["status"], "failed")
            self.assertIn("task exploded", status["error"])

    def test_cli_summary_preserves_sanitizer_compile_timeout(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            config_path = self.write_fixture(root)
            code_path = root / "generated" / "missing" / "code.c"
            code_path.parent.mkdir(parents=True)
            code_path.write_text(
                "int answer(void) { return 42; }\n", encoding="utf-8"
            )
            strict_pass = {
                "compile_success": True,
                "returncode": 0,
                "warning_free": True,
                "diagnostics": "",
                "diagnostics_truncated": False,
                "verdict": "pass",
            }
            compile_timeout = {
                "compile_success": False,
                "returncode": None,
                "warning_free": False,
                "diagnostics": "compiler timed out",
                "diagnostics_truncated": False,
                "verdict": "timeout",
            }
            with (
                patch("quality_c.REPO", root),
                patch(
                    "quality_c.probe_sanitizer",
                    return_value={
                        "supported": True,
                        "verdict": "supported",
                        "compile": {},
                        "run": {},
                        "execution_protections": {},
                    },
                ),
                patch(
                    "quality_c.collect_run_metadata",
                    return_value={"run_id": "timeout-summary"},
                ),
                patch("quality_c.compile_object", return_value=strict_pass),
                patch("quality_c.compile_source", return_value=compile_timeout),
            ):
                exit_code = main([
                    "--config", str(config_path), "--run-id", "timeout-summary"
                ])

            summary = json.loads(
                (
                    root
                    / "results"
                    / "runs"
                    / "timeout-summary"
                    / "quality_summary.json"
                ).read_text(encoding="utf-8")
            )
            row = summary["tasks"][0]
            self.assertEqual(exit_code, 0)
            self.assertEqual(row["strict_verdict"], "pass")
            self.assertEqual(row["sanitizer_verdict"], "sanitizer_compile_timeout")
            self.assertEqual(row["verdict"], "sanitizer_compile_timeout")
            self.assertEqual(row["findings"], ["sanitizer_compile_timeout"])


if __name__ == "__main__":
    unittest.main()

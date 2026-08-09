"""Tests for benchmark functional verdict aggregation."""
import hashlib
import io
import json
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch


REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "src"))

import evaluate
from evaluate import is_functional_pass, load_quality_results, summarize_rows


def _write_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, indent=2) + "\n", encoding="utf-8")


def _task(task_id):
    return {
        "id": task_id,
        "category": "unit",
        "language": "c",
        "title": task_id,
        "description": "fixture task",
        "signature": "int fixture(void)",
        "result_format": "integer",
        "tests": [{"call": "fixture()", "expected": 1}],
    }


def _make_quality_repo(root, run_id="quality_run"):
    config_path = root / "configs" / "qwen25coder7b.yaml"
    config_path.parent.mkdir(parents=True)
    config_path.write_text(
        "pipeline:\n"
        "  tasks_file: data/tasks.jsonl\n"
        "  generated_dir: generated\n"
        "  results_dir: results\n",
        encoding="utf-8",
    )
    tasks_path = root / "data" / "tasks.jsonl"
    tasks_path.parent.mkdir(parents=True)
    tasks = [_task("task_a"), _task("task_b")]
    tasks_path.write_text(
        "".join(json.dumps(task) + "\n" for task in tasks), encoding="utf-8"
    )
    for task in tasks:
        task_id = task["id"]
        _write_json(root / "generated" / task_id / "compile.json", {
            "compile_success": True,
        })
        _write_json(root / "results" / f"{task_id}.json", {
            "verdict": "pass", "passed": 1, "total": 1,
        })

    quality_rows = [
        {
            "task_id": task["id"],
            "warning_free": True,
            "sanitizer_pass": True,
            "detail": {"retained": True},
        }
        for task in tasks
    ]
    run_dir = root / "results" / "runs" / run_id
    _write_json(run_dir / "status.json", {
        "run_id": run_id, "status": "complete", "tasks": len(tasks),
    })
    _write_json(run_dir / "metadata.json", {
        "run_id": run_id,
        "tasks": {
            "path": "data/tasks.jsonl",
            "sha256": hashlib.sha256(tasks_path.read_bytes()).hexdigest(),
        },
        "sanitizer_probe": {"supported": True, "verdict": "supported"},
    })
    _write_json(run_dir / "quality_summary.json", {
        "run_id": run_id, "tasks": quality_rows,
    })
    return run_dir


def _run_main(root, argv):
    stdout = io.StringIO()
    stderr = io.StringIO()
    with patch.object(evaluate, "REPO", root):
        with redirect_stdout(stdout), redirect_stderr(stderr):
            return_code = evaluate.main(argv)
    return return_code, stdout.getvalue(), stderr.getvalue()


class LoadQualityResultsTests(unittest.TestCase):
    def test_maps_rows_by_task_id_and_retains_fields(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "quality_summary.json"
            rows = [
                {"task_id": "task_a", "warning_free": True, "extra": 1},
                {"task_id": "task_b", "warning_free": False, "extra": 2},
            ]
            _write_json(path, {"run_id": "run", "tasks": rows})

            loaded = load_quality_results(path)

        self.assertEqual(loaded, {"task_a": rows[0], "task_b": rows[1]})

    def test_rejects_duplicate_task_ids(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "quality_summary.json"
            _write_json(path, {"tasks": [
                {"task_id": "task_a"}, {"task_id": "task_a"},
            ]})

            with self.assertRaisesRegex(ValueError, "duplicate.*task_a"):
                load_quality_results(path)

    def test_rejects_malformed_or_unsafe_task_ids(self):
        malformed_rows = [
            {},
            {"task_id": ""},
            {"task_id": "../task"},
            {"task_id": "task/name"},
            {"task_id": 7},
        ]
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "quality_summary.json"
            for row in malformed_rows:
                with self.subTest(row=row):
                    _write_json(path, {"tasks": [row]})
                    with self.assertRaisesRegex(ValueError, "task_id.*safe"):
                        load_quality_results(path)

    def test_rejects_malformed_payload_shapes(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "quality_summary.json"
            for payload, message in (
                ([], "object"),
                ({}, "tasks.*list"),
                ({"tasks": ["task_a"]}, r"tasks\[0\].*object"),
            ):
                with self.subTest(payload=payload):
                    _write_json(path, payload)
                    with self.assertRaisesRegex(ValueError, message):
                        load_quality_results(path)


class QualityModeTests(unittest.TestCase):
    def test_default_mode_preserves_historical_outputs(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            run_dir = _make_quality_repo(root)
            quality_before = {
                path.name: path.read_bytes()
                for path in run_dir.iterdir()
            }

            code, stdout, stderr = _run_main(root, [])

            expected_summary = {
                "total_tasks": 2,
                "Compile@1": 1.0,
                "Functional@1": 1.0,
                "TestPassRate": 1.0,
                "test_cases": {"passed": 2, "total": 2},
                "error_distribution": {"pass": 2},
                "by_category": {
                    "unit": {
                        "n": 2, "Compile@1": 1.0, "Functional@1": 1.0,
                    },
                },
            }
            expected_csv = (
                "id,category,compile,functional,test_pass_rate,error_type,note\r\n"
                "task_a,unit,1,1,1.00,pass,\r\n"
                "task_b,unit,1,1,1.00,pass,\r\n"
            ).encode()
            expected_stdout = (
                "Compile@1     = 1.0000 (2/2)\n"
                "Functional@1  = 1.0000 (2/2)\n"
                "TestPassRate  = 1.0000 (2/2)\n"
                "errors        = {'pass': 2}\n"
                f"-> {root / 'results' / 'results.csv'}\n"
                f"-> {root / 'results' / 'summary.json'}\n"
            )

            self.assertEqual(code, 0, stderr)
            self.assertEqual(stdout, expected_stdout)
            self.assertEqual((root / "results" / "results.csv").read_bytes(), expected_csv)
            self.assertEqual(
                (root / "results" / "summary.json").read_bytes(),
                json.dumps(expected_summary, ensure_ascii=False, indent=2).encode(),
            )
            self.assertEqual(
                {path.name: path.read_bytes() for path in run_dir.iterdir()},
                quality_before,
            )

    def test_refuses_unsafe_run_id_traversal(self):
        with tempfile.TemporaryDirectory() as temporary:
            code, _, stderr = _run_main(Path(temporary), [
                "--quality-run-id", "../outside",
            ])

        self.assertNotEqual(code, 0)
        self.assertRegex(stderr, "run ID.*single-component")

    def test_refuses_resolved_run_directory_escape(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            _make_quality_repo(root)
            outside = root / "outside"
            outside.mkdir()
            runs_dir = root / "results" / "runs"
            (runs_dir / "escaped_run").symlink_to(outside, target_is_directory=True)

            code, _, stderr = _run_main(root, [
                "--quality-run-id", "escaped_run",
            ])

        self.assertNotEqual(code, 0)
        self.assertRegex(stderr, "escapes.*results/runs")

    def test_writes_only_versioned_combined_summary(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            run_dir = _make_quality_repo(root)
            baseline_summary = root / "results" / "summary.json"
            baseline_csv = root / "results" / "results.csv"
            baseline_summary.write_bytes(b"baseline summary sentinel\n")
            baseline_csv.write_bytes(b"baseline csv sentinel\n")

            code, stdout, stderr = _run_main(root, [
                "--quality-run-id", "quality_run",
            ])

            self.assertEqual(code, 0, stderr)
            combined = json.loads((run_dir / "summary.json").read_text(encoding="utf-8"))
            self.assertEqual(combined["total_tasks"], 2)
            self.assertEqual(combined["quality_tasks"], 2)
            for metric in (
                "Compile@1", "Functional@1", "TestPassRate",
                "WarningFree@1", "SanitizerPass@1",
            ):
                self.assertEqual(combined[metric], 1.0)
            self.assertTrue((run_dir / "summary.json").read_bytes().endswith(b"\n"))
            self.assertEqual(baseline_summary.read_bytes(), b"baseline summary sentinel\n")
            self.assertEqual(baseline_csv.read_bytes(), b"baseline csv sentinel\n")
            self.assertIn(str(run_dir / "summary.json"), stdout)

    def test_reads_quality_summary_once_before_publishing(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            _make_quality_repo(root)
            original_read_text = Path.read_text
            quality_reads = 0

            def tracking_read_text(path, *args, **kwargs):
                nonlocal quality_reads
                if path.name == "quality_summary.json":
                    quality_reads += 1
                return original_read_text(path, *args, **kwargs)

            with patch.object(Path, "read_text", tracking_read_text):
                code, _, stderr = _run_main(
                    root, ["--quality-run-id", "quality_run"]
                )

        self.assertEqual(code, 0, stderr)
        self.assertEqual(quality_reads, 1)

    def test_rejects_incomplete_status(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            run_dir = _make_quality_repo(root)
            _write_json(run_dir / "status.json", {
                "run_id": "quality_run", "status": "running",
            })

            code, _, stderr = _run_main(root, ["--quality-run-id", "quality_run"])

        self.assertNotEqual(code, 0)
        self.assertRegex(stderr, "status.*complete")

    def test_rejects_mismatched_artifact_run_ids(self):
        artifact_files = ("status.json", "metadata.json", "quality_summary.json")
        for artifact_file in artifact_files:
            with self.subTest(artifact_file=artifact_file):
                with tempfile.TemporaryDirectory() as temporary:
                    root = Path(temporary)
                    run_dir = _make_quality_repo(root)
                    path = run_dir / artifact_file
                    payload = json.loads(path.read_text(encoding="utf-8"))
                    payload["run_id"] = "different_run"
                    _write_json(path, payload)

                    code, _, stderr = _run_main(
                        root, ["--quality-run-id", "quality_run"]
                    )

                self.assertNotEqual(code, 0)
                self.assertRegex(stderr, "run_id.*quality_run")

    def test_rejects_mismatched_task_hash(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            run_dir = _make_quality_repo(root)
            metadata_path = run_dir / "metadata.json"
            metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
            metadata["tasks"]["sha256"] = "0" * 64
            _write_json(metadata_path, metadata)

            code, _, stderr = _run_main(root, ["--quality-run-id", "quality_run"])

        self.assertNotEqual(code, 0)
        self.assertRegex(stderr, "task.*hash.*current")

    def test_rejects_unsupported_or_malformed_sanitizer_probe(self):
        probes = (
            {"supported": False, "verdict": "unsupported"},
            {"supported": "true"},
            None,
        )
        for probe in probes:
            with self.subTest(probe=probe):
                with tempfile.TemporaryDirectory() as temporary:
                    root = Path(temporary)
                    run_dir = _make_quality_repo(root)
                    metadata_path = run_dir / "metadata.json"
                    metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
                    metadata["sanitizer_probe"] = probe
                    _write_json(metadata_path, metadata)

                    code, _, stderr = _run_main(
                        root, ["--quality-run-id", "quality_run"]
                    )

                self.assertNotEqual(code, 0)
                self.assertRegex(stderr, "sanitizer probe.*supported")

    def test_rejects_partial_or_malformed_quality_coverage(self):
        for quality_rows, message in (
            ([{"task_id": "task_a", "warning_free": True, "sanitizer_pass": True}], "missing.*task_b"),
            ([
                {"task_id": "task_a", "warning_free": True, "sanitizer_pass": True},
                {"task_id": "task_b", "warning_free": "true", "sanitizer_pass": True},
            ], "warning_free.*bool"),
        ):
            with self.subTest(message=message):
                with tempfile.TemporaryDirectory() as temporary:
                    root = Path(temporary)
                    run_dir = _make_quality_repo(root)
                    _write_json(run_dir / "quality_summary.json", {
                        "run_id": "quality_run", "tasks": quality_rows,
                    })

                    code, _, stderr = _run_main(
                        root, ["--quality-run-id", "quality_run"]
                    )

                self.assertNotEqual(code, 0)
                self.assertRegex(stderr, message)

    def test_refuses_to_overwrite_existing_versioned_summary(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            run_dir = _make_quality_repo(root)
            summary_path = run_dir / "summary.json"
            summary_path.write_bytes(b"existing summary sentinel\n")

            code, _, stderr = _run_main(root, ["--quality-run-id", "quality_run"])

            self.assertNotEqual(code, 0)
            self.assertRegex(stderr, "summary.*already exists")
            self.assertEqual(summary_path.read_bytes(), b"existing summary sentinel\n")


class FunctionalPassTests(unittest.TestCase):
    def test_only_pass_verdict_with_all_cases_passing_is_functional(self):
        self.assertTrue(is_functional_pass("pass", 2, 2))
        self.assertFalse(is_functional_pass("unexpected_output", 2, 2))


class SummaryRowsTests(unittest.TestCase):
    def test_aggregates_compile_functional_and_test_case_metrics(self):
        rows = [
            {"category": "a", "compile": "1", "functional": "1", "passed": 2, "total": 2,
             "error_type": "pass"},
            {"category": "a", "compile": "1", "functional": "0", "passed": 1, "total": 2,
             "error_type": "wrong_answer"},
            {"category": "b", "compile": "0", "functional": "0", "passed": 0, "total": 0,
             "error_type": "compile_error"},
        ]

        summary = summarize_rows(rows)

        self.assertEqual(summary["Compile@1"], 0.6667)
        self.assertEqual(summary["Functional@1"], 0.3333)
        self.assertEqual(summary["TestPassRate"], 0.75)
        self.assertEqual(summary["test_cases"], {"passed": 3, "total": 4})
        self.assertEqual(summary["by_category"]["a"], {
            "n": 2, "Compile@1": 1.0, "Functional@1": 0.5,
        })

    def test_quality_metrics_do_not_change_baseline_metrics(self):
        rows = [{
            "id": "a", "category": "a", "compile": "1", "functional": "1", "passed": 1, "total": 1,
            "error_type": "pass",
        }]

        summary = summarize_rows(rows, {
            "a": {"warning_free": False, "sanitizer_pass": True},
        })

        self.assertEqual(summary["Compile@1"], 1.0)
        self.assertEqual(summary["Functional@1"], 1.0)
        self.assertEqual(summary["TestPassRate"], 1.0)
        self.assertEqual(summary["quality_tasks"], 1)
        self.assertEqual(summary["WarningFree@1"], 0.0)
        self.assertEqual(summary["SanitizerPass@1"], 1.0)

    def test_quality_requires_coverage_for_every_row_id(self):
        rows = [
            {"id": "a", "category": "a", "compile": "1", "functional": "1", "error_type": "pass"},
            {"id": "b", "category": "b", "compile": "1", "functional": "1", "error_type": "pass"},
        ]

        with self.assertRaisesRegex(ValueError, "missing.*b"):
            summarize_rows(rows, {"a": {"warning_free": True, "sanitizer_pass": True}})

    def test_quality_rejects_unknown_task_id(self):
        rows = [{"id": "a", "category": "a", "compile": "1", "functional": "1", "error_type": "pass"}]

        with self.assertRaisesRegex(ValueError, "unknown.*b"):
            summarize_rows(rows, {
                "a": {"warning_free": True, "sanitizer_pass": True},
                "b": {"warning_free": True, "sanitizer_pass": True},
            })

    def test_quality_requires_both_boolean_flags(self):
        rows = [{"id": "a", "category": "a", "compile": "1", "functional": "1", "error_type": "pass"}]

        with self.assertRaisesRegex(ValueError, "sanitizer_pass"):
            summarize_rows(rows, {"a": {"warning_free": True}})
        with self.assertRaisesRegex(ValueError, "warning_free.*bool"):
            summarize_rows(rows, {"a": {"warning_free": "true", "sanitizer_pass": True}})

    def test_quality_rejects_missing_or_duplicate_row_ids(self):
        with self.assertRaisesRegex(ValueError, "missing id"):
            summarize_rows([{"category": "a", "compile": "1", "functional": "1", "error_type": "pass"}], {})
        duplicate_rows = [
            {"id": "a", "category": "a", "compile": "1", "functional": "1", "error_type": "pass"},
            {"id": "a", "category": "a", "compile": "1", "functional": "1", "error_type": "pass"},
        ]
        with self.assertRaisesRegex(ValueError, "duplicate.*a"):
            summarize_rows(duplicate_rows, {"a": {"warning_free": True, "sanitizer_pass": True}})

    def test_defaults_missing_test_case_counts_to_zero(self):
        summary = summarize_rows([
            {"category": "a", "compile": "1", "functional": "1", "error_type": "pass"},
        ])

        self.assertEqual(summary["test_cases"], {"passed": 0, "total": 0})
        self.assertEqual(summary["TestPassRate"], 0)

    def test_empty_rows_allow_empty_quality_data(self):
        summary = summarize_rows([], {})

        self.assertEqual(summary["quality_tasks"], 0)
        self.assertEqual(summary["WarningFree@1"], 0)
        self.assertEqual(summary["SanitizerPass@1"], 0)


if __name__ == "__main__":
    unittest.main()

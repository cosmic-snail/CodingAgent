"""Tests for benchmark functional verdict aggregation."""
import hashlib
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from contextlib import ExitStack, redirect_stderr, redirect_stdout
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
    config_hash = hashlib.sha256(config_path.read_bytes()).hexdigest()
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
            "strict_verdict": "pass",
            "sanitizer_verdict": "pass",
            "verdict": "pass",
            "findings": [],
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
        "config": {
            "path": "configs/qwen25coder7b.yaml",
            "sha256": config_hash,
        },
        "tasks": {
            "path": "data/tasks.jsonl",
            "sha256": hashlib.sha256(tasks_path.read_bytes()).hexdigest(),
        },
        "sanitizer_supported": True,
        "sanitizer_probe": {"supported": True, "verdict": "supported"},
    })
    _write_json(run_dir / "quality_summary.json", {
        "run_id": run_id, "tasks": quality_rows,
    })
    return run_dir


def _run_main(root, argv):
    stdout = io.StringIO()
    stderr = io.StringIO()
    evaluated_root = root.resolve() if "--quality-run-id" in argv else root
    with patch.object(evaluate, "REPO", evaluated_root), patch.object(
        evaluate,
        "_git_commit_from_pinned_repo",
        return_value=("0123456789abcdef0123456789abcdef01234567", []),
    ):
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
    def test_atomic_noreplace_platform_selection_fails_closed(self):
        self.assertEqual(
            evaluate._noreplace_rename_api("darwin"),
            ("renameatx_np", evaluate.RENAME_EXCL),
        )
        self.assertEqual(
            evaluate._noreplace_rename_api("linux"),
            ("renameat2", evaluate.RENAME_NOREPLACE),
        )
        with self.assertRaisesRegex(RuntimeError, "atomic no-replace"):
            evaluate._noreplace_rename_api("win32")

    def test_git_commit_is_read_from_pinned_repository_fd(self):
        with ExitStack() as cleanup:
            repo_fd, ancestry = evaluate._pin_absolute_directory(
                REPO_ROOT.resolve(), cleanup
            )
            evaluate._validate_pinned_ancestry(ancestry)
            actual, _ = evaluate._git_commit_from_pinned_repo(
                repo_fd,
                REPO_ROOT.resolve().parts[1:],
                ancestry[0][0],
                cleanup,
            )

        expected = subprocess.run(
            ["git", "-C", str(REPO_ROOT), "rev-parse", "HEAD"],
            check=True,
            capture_output=True,
            text=True,
        ).stdout.strip()
        self.assertEqual(actual, expected)

    def test_external_git_dir_environment_cannot_override_pinned_repository(self):
        with tempfile.TemporaryDirectory() as temporary, ExitStack() as cleanup:
            repo_fd, ancestry = evaluate._pin_absolute_directory(
                REPO_ROOT.resolve(), cleanup
            )
            with patch.dict(os.environ, {"GIT_DIR": str(Path(temporary) / "evil") }):
                actual, _ = evaluate._git_commit_from_pinned_repo(
                    repo_fd,
                    REPO_ROOT.resolve().parts[1:],
                    ancestry[0][0],
                    cleanup,
                )

        expected = subprocess.run(
            ["git", "-C", str(REPO_ROOT), "rev-parse", "HEAD"],
            check=True,
            capture_output=True,
            text=True,
        ).stdout.strip()
        self.assertEqual(actual, expected)

    def test_worktree_gitdir_swap_uses_pinned_git_tree_or_fails_closed(self):
        original_commit = "1" * 40
        replacement_commit = "2" * 40
        with tempfile.TemporaryDirectory() as temporary, ExitStack() as cleanup:
            top = Path(temporary).resolve()
            repo = top / "repo"
            gitdir = top / "gitdir"
            moved_gitdir = top / "moved-gitdir"
            common = top / "common"
            repo.mkdir()
            gitdir.mkdir()
            (common / "refs" / "heads").mkdir(parents=True)
            (repo / ".git").write_text(f"gitdir: {gitdir}\n", encoding="utf-8")
            (gitdir / "commondir").write_text("../common\n", encoding="utf-8")
            (gitdir / "HEAD").write_text("ref: refs/heads/main\n", encoding="utf-8")
            (common / "refs" / "heads" / "main").write_text(
                original_commit + "\n", encoding="utf-8"
            )
            repo_fd, ancestry = evaluate._pin_absolute_directory(repo, cleanup)
            original_validate = evaluate._validate_pinned_ancestry
            swapped = False

            def swap_after_git_pin(entries):
                nonlocal swapped
                original_validate(entries)
                if not swapped and any(name == "gitdir" for _, name, _ in entries):
                    gitdir.rename(moved_gitdir)
                    gitdir.mkdir()
                    (gitdir / "HEAD").write_text(replacement_commit + "\n", encoding="utf-8")
                    swapped = True

            with patch.object(
                evaluate, "_validate_pinned_ancestry", swap_after_git_pin
            ):
                try:
                    actual, _ = evaluate._git_commit_from_pinned_repo(
                        repo_fd, repo.parts[1:], ancestry[0][0], cleanup
                    )
                except RuntimeError:
                    actual = None

            self.assertTrue(swapped)
            self.assertIn(actual, (None, original_commit))

    def test_moving_repository_parent_after_initial_validation_fails_closed(self):
        with tempfile.TemporaryDirectory() as temporary:
            top = Path(temporary)
            container = top / "container"
            root = container / "repo"
            moved_container = top / "moved-container"
            outside = top / "outside"
            _make_quality_repo(root)
            _make_quality_repo(outside / "repo")
            original_validate = evaluate._validate_pinned_ancestry
            moved = False

            def move_parent_after_validation(ancestry):
                nonlocal moved
                original_validate(ancestry)
                if not moved:
                    container.rename(moved_container)
                    container.symlink_to(outside, target_is_directory=True)
                    moved = True

            with patch.object(
                evaluate,
                "_validate_pinned_ancestry",
                move_parent_after_validation,
            ):
                code, _, stderr = _run_main(
                    root, ["--quality-run-id", "quality_run"]
                )

            self.assertTrue(moved)
            self.assertNotEqual(code, 0)
            self.assertRegex(stderr, "ancestry|changed|symlink")
            self.assertFalse(
                (outside / "repo" / "results" / "aggregates" / "quality_run")
                .exists()
            )

    def test_repository_aba_cannot_mix_path_inputs_with_pinned_publication(self):
        with tempfile.TemporaryDirectory() as temporary:
            parent = Path(temporary)
            root = parent / "repo"
            pinned_root = parent / "pinned-repo"
            replacement_root = parent / "replacement-repo"
            _make_quality_repo(root)
            original_validate = evaluate._validate_pinned_ancestry
            original_collect = evaluate._collect_rows_pinned
            swapped = False
            restored = False

            def swap_after_initial_validation(ancestry):
                nonlocal swapped
                original_validate(ancestry)
                if not swapped:
                    root.rename(pinned_root)
                    _make_quality_repo(root)
                    _write_json(root / "generated" / "task_a" / "compile.json", {
                        "compile_success": False,
                        "error": "attacker compile failure",
                    })
                    swapped = True

            def collect_then_restore(*args, **kwargs):
                nonlocal restored
                result = original_collect(*args, **kwargs)
                root.rename(replacement_root)
                pinned_root.rename(root)
                restored = True
                return result

            with patch.object(
                evaluate,
                "_validate_pinned_ancestry",
                swap_after_initial_validation,
            ), patch.object(
                evaluate,
                "_collect_rows_pinned",
                collect_then_restore,
            ):
                code, _, stderr = _run_main(
                    root, ["--quality-run-id", "quality_run"]
                )

            self.assertTrue(swapped)
            self.assertTrue(restored)
            if code != 0:
                self.assertRegex(stderr, "ancestry|changed|repository")
            else:
                summary = json.loads(
                    (root / "results" / "aggregates" / "quality_run" / "summary.json")
                    .read_text(encoding="utf-8")
                )
                self.assertEqual(summary["Compile@1"], 1.0)
                self.assertEqual(summary["Functional@1"], 1.0)
                self.assertEqual(summary["TestPassRate"], 1.0)

    def test_repository_root_swap_after_pin_is_detected_before_success(self):
        with tempfile.TemporaryDirectory() as temporary:
            parent = Path(temporary)
            root = parent / "repo"
            pinned_root = parent / "pinned-repo"
            _make_quality_repo(root)
            original_validate = evaluate._validate_pinned_ancestry
            swapped = False

            def swap_after_validation(ancestry):
                nonlocal swapped
                original_validate(ancestry)
                if not swapped:
                    root.rename(pinned_root)
                    _make_quality_repo(root)
                    swapped = True

            with patch.object(
                evaluate, "_validate_pinned_ancestry", swap_after_validation
            ):
                code, _, stderr = _run_main(
                    root, ["--quality-run-id", "quality_run"]
                )

            self.assertTrue(swapped)
            self.assertNotEqual(code, 0)
            self.assertRegex(stderr, "repository|ancestry|changed")
            self.assertFalse(
                (root / "results" / "aggregates" / "quality_run").exists()
            )

    def test_results_ancestor_swap_after_repo_pin_cannot_redirect_publication(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            _make_quality_repo(root)
            original_results = root / "results"
            pinned_results = root / "pinned-results"
            outside = root / "outside-results"
            (outside / "aggregates").mkdir(parents=True)
            original_validate = evaluate._validate_pinned_ancestry
            swapped = False

            def swap_after_validation(ancestry):
                nonlocal swapped
                original_validate(ancestry)
                if not swapped:
                    original_results.rename(pinned_results)
                    original_results.symlink_to(outside, target_is_directory=True)
                    swapped = True

            with patch.object(
                evaluate, "_validate_pinned_ancestry", swap_after_validation
            ):
                code, _, stderr = _run_main(
                    root, ["--quality-run-id", "quality_run"]
                )

            self.assertTrue(swapped, "repository root was never pinned")
            self.assertNotEqual(code, 0)
            self.assertRegex(stderr, "results_dir|ancestor|symlink|changed")
            self.assertFalse((outside / "aggregates" / "quality_run").exists())

    def test_rejects_absolute_or_unsafe_results_dir(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            run_dir = _make_quality_repo(root)
            config_path = root / "configs" / "qwen25coder7b.yaml"
            metadata_path = run_dir / "metadata.json"

            for configured in (
                str(root / "results"),
                "results/../results",
                "results//nested",
                ".",
                "",
            ):
                with self.subTest(results_dir=configured):
                    config_path.write_text(
                        "pipeline:\n"
                        "  tasks_file: data/tasks.jsonl\n"
                        "  generated_dir: generated\n"
                        f"  results_dir: {json.dumps(configured)}\n",
                        encoding="utf-8",
                    )
                    metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
                    metadata["config"]["sha256"] = hashlib.sha256(
                        config_path.read_bytes()
                    ).hexdigest()
                    _write_json(metadata_path, metadata)

                    code, _, stderr = _run_main(
                        root, ["--quality-run-id", "quality_run"]
                    )

                    self.assertNotEqual(code, 0)
                    self.assertRegex(stderr, "results_dir.*relative safe path")

    def test_dual_timeout_preserves_per_channel_finding_multiplicity(self):
        row = {
            "task_id": "timed_out",
            "warning_free": False,
            "sanitizer_pass": False,
            "strict_verdict": "timeout",
            "sanitizer_verdict": "timeout",
            "verdict": "timeout",
            "findings": ["timeout", "timeout"],
        }

        try:
            evaluate._validate_quality_rows({"timed_out": row}, True)
        except ValueError as exc:
            self.fail(f"valid per-channel timeout evidence was rejected: {exc}")

    def test_rejects_wrong_finding_multiplicity_or_lane_order(self):
        rows = (
            {
                "task_id": "timed_out",
                "warning_free": False,
                "sanitizer_pass": False,
                "strict_verdict": "timeout",
                "sanitizer_verdict": "timeout",
                "verdict": "timeout",
                "findings": ["timeout"],
            },
            {
                "task_id": "ordered",
                "warning_free": False,
                "sanitizer_pass": False,
                "strict_verdict": "strict_warning",
                "sanitizer_verdict": "timeout",
                "verdict": "strict_warning",
                "findings": ["timeout", "strict_warning"],
            },
        )
        for row in rows:
            with self.subTest(task_id=row["task_id"]):
                with self.assertRaisesRegex(ValueError, "findings"):
                    evaluate._validate_quality_rows({row["task_id"]: row}, True)

    def test_no_generation_row_is_valid_with_or_without_sanitizer_support(self):
        row = {
            "task_id": "missing",
            "warning_free": False,
            "sanitizer_pass": False,
            "strict_verdict": "no_generation",
            "sanitizer_verdict": "no_generation",
            "verdict": "no_generation",
            "findings": ["no_generation"],
        }
        for sanitizer_available in (True, False):
            with self.subTest(sanitizer_available=sanitizer_available):
                try:
                    evaluate._validate_quality_rows(
                        {"missing": row}, sanitizer_available
                    )
                except ValueError as exc:
                    self.fail(f"valid producer no_generation row was rejected: {exc}")

    def test_rejects_contradictory_no_generation_rows(self):
        valid = {
            "task_id": "missing",
            "warning_free": False,
            "sanitizer_pass": False,
            "strict_verdict": "no_generation",
            "sanitizer_verdict": "no_generation",
            "verdict": "no_generation",
            "findings": ["no_generation"],
        }
        mutations = (
            {"warning_free": True},
            {"sanitizer_pass": True},
            {"strict_verdict": "pass"},
            {"sanitizer_verdict": "pass"},
            {"verdict": "pass"},
            {"findings": []},
            {"findings": ["no_generation", "no_generation"]},
        )
        for mutation in mutations:
            with self.subTest(mutation=mutation):
                row = dict(valid)
                row.update(mutation)
                with self.assertRaisesRegex(ValueError, "missing.*no_generation"):
                    evaluate._validate_quality_rows({"missing": row}, True)

    def test_aggregates_mixed_pass_and_no_generation_fixture(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            run_dir = _make_quality_repo(root)
            (root / "generated" / "task_b" / "compile.json").unlink()
            quality_path = run_dir / "quality_summary.json"
            quality = json.loads(quality_path.read_text(encoding="utf-8"))
            quality["tasks"][1] = {
                "task_id": "task_b",
                "warning_free": False,
                "sanitizer_pass": False,
                "strict_verdict": "no_generation",
                "sanitizer_verdict": "no_generation",
                "verdict": "no_generation",
                "findings": ["no_generation"],
            }
            _write_json(quality_path, quality)

            code, _, stderr = _run_main(root, [
                "--quality-run-id", "quality_run",
            ])

            self.assertEqual(code, 0, stderr)
            summary = json.loads(
                (root / "results" / "aggregates" / "quality_run" / "summary.json")
                .read_text(encoding="utf-8")
            )
            self.assertEqual(summary["total_tasks"], 2)
            self.assertEqual(summary["quality_tasks"], 2)
            self.assertEqual(summary["Compile@1"], 0.5)
            self.assertEqual(summary["Functional@1"], 0.5)
            self.assertEqual(summary["TestPassRate"], 1.0)
            self.assertEqual(summary["WarningFree@1"], 0.5)
            self.assertEqual(summary["SanitizerPass@1"], 0.5)

    def test_missing_generated_task_directory_preserves_no_generation(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            run_dir = _make_quality_repo(root)
            compile_path = root / "generated" / "task_b" / "compile.json"
            compile_path.unlink()
            compile_path.parent.rmdir()
            quality_path = run_dir / "quality_summary.json"
            quality = json.loads(quality_path.read_text(encoding="utf-8"))
            quality["tasks"][1] = {
                "task_id": "task_b",
                "warning_free": False,
                "sanitizer_pass": False,
                "strict_verdict": "no_generation",
                "sanitizer_verdict": "no_generation",
                "verdict": "no_generation",
                "findings": ["no_generation"],
            }
            _write_json(quality_path, quality)

            code, _, stderr = _run_main(
                root, ["--quality-run-id", "quality_run"]
            )

            self.assertEqual(code, 0, stderr)
            summary = json.loads(
                (root / "results" / "aggregates" / "quality_run" / "summary.json")
                .read_text(encoding="utf-8")
            )
            self.assertEqual(summary["Compile@1"], 0.5)
            self.assertEqual(summary["Functional@1"], 0.5)
            self.assertEqual(summary["WarningFree@1"], 0.5)
            self.assertEqual(summary["SanitizerPass@1"], 0.5)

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

    def test_rejects_run_directory_symlink_even_with_contained_target(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            target = _make_quality_repo(root, "target_run")
            (target.parent / "alias_run").symlink_to(target, target_is_directory=True)

            code, _, stderr = _run_main(root, [
                "--quality-run-id", "alias_run",
            ])

        self.assertNotEqual(code, 0)
        self.assertRegex(stderr, "run directory.*symlink")

    def test_publishes_immutable_aggregate_with_provenance(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            run_dir = _make_quality_repo(root)
            baseline_summary = root / "results" / "summary.json"
            baseline_csv = root / "results" / "results.csv"
            baseline_summary.write_bytes(b"baseline summary sentinel\n")
            baseline_csv.write_bytes(b"baseline csv sentinel\n")
            source_before = {
                path.name: path.read_bytes() for path in run_dir.iterdir()
            }

            code, stdout, stderr = _run_main(root, [
                "--quality-run-id", "quality_run",
            ])

            self.assertEqual(code, 0, stderr)
            aggregate_dir = root / "results" / "aggregates" / "quality_run"
            self.assertTrue(aggregate_dir.is_dir(), "aggregate directory was not published")
            summary_path = aggregate_dir / "summary.json"
            combined = json.loads(summary_path.read_text(encoding="utf-8"))
            self.assertEqual(combined["total_tasks"], 2)
            self.assertEqual(combined["quality_tasks"], 2)
            self.assertTrue(combined["sanitizer_available"])
            self.assertEqual(combined["sanitizer_tasks"], 2)
            for metric in (
                "Compile@1", "Functional@1", "TestPassRate",
                "WarningFree@1", "SanitizerPass@1",
            ):
                self.assertEqual(combined[metric], 1.0)
            self.assertTrue(summary_path.read_bytes().endswith(b"\n"))
            self.assertEqual(
                set(path.name for path in aggregate_dir.iterdir()),
                {"summary.json", "provenance.json", "status.json", "inputs"},
            )
            aggregate_status = json.loads(
                (aggregate_dir / "status.json").read_text(encoding="utf-8")
            )
            self.assertEqual(aggregate_status["status"], "complete")
            provenance = json.loads(
                (aggregate_dir / "provenance.json").read_text(encoding="utf-8")
            )
            self.assertEqual(provenance["source_quality_run"]["run_id"], "quality_run")
            self.assertRegex(provenance["aggregate_git_commit"], r"^[0-9a-f]{40}$")
            self.assertEqual(
                provenance["config"]["sha256"],
                hashlib.sha256((root / "configs" / "qwen25coder7b.yaml").read_bytes()).hexdigest(),
            )
            self.assertEqual(
                provenance["tasks"]["sha256"],
                hashlib.sha256((root / "data" / "tasks.jsonl").read_bytes()).hexdigest(),
            )
            self.assertEqual(len(provenance["baseline_inputs"]), 4)
            self.assertTrue(all(
                set(item) == {"source_path", "snapshot_path", "sha256"}
                for item in provenance["baseline_inputs"]
            ))
            for item in provenance["baseline_inputs"]:
                snapshot = aggregate_dir / item["snapshot_path"]
                self.assertTrue(snapshot.is_file())
                self.assertEqual(
                    hashlib.sha256(snapshot.read_bytes()).hexdigest(),
                    item["sha256"],
                )
            for artifact_name, artifact in provenance["source_artifacts"].items():
                self.assertEqual(
                    artifact["sha256"], hashlib.sha256(source_before[artifact_name]).hexdigest()
                )
            self.assertEqual(baseline_summary.read_bytes(), b"baseline summary sentinel\n")
            self.assertEqual(baseline_csv.read_bytes(), b"baseline csv sentinel\n")
            self.assertEqual(
                {path.name: path.read_bytes() for path in run_dir.iterdir()},
                source_before,
            )
            self.assertIn(str(summary_path), stdout)

    def test_baseline_snapshots_remain_verifiable_after_sources_change_or_disappear(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            _make_quality_repo(root)
            sources = sorted((root / "generated").glob("*/compile.json")) + sorted(
                (root / "results").glob("task_*.json")
            )
            expected = {
                str(path.relative_to(root)): path.read_bytes() for path in sources
            }

            code, _, stderr = _run_main(
                root, ["--quality-run-id", "quality_run"]
            )
            self.assertEqual(code, 0, stderr)
            for index, path in enumerate(sources):
                if index % 2:
                    path.unlink()
                else:
                    path.write_bytes(b"rewritten source\n")

            aggregate = root / "results" / "aggregates" / "quality_run"
            provenance = json.loads(
                (aggregate / "provenance.json").read_text(encoding="utf-8")
            )
            for item in provenance["baseline_inputs"]:
                snapshot = aggregate / item["snapshot_path"]
                data = snapshot.read_bytes()
                self.assertEqual(data, expected[item["source_path"]])
                self.assertEqual(hashlib.sha256(data).hexdigest(), item["sha256"])
            summary = json.loads(
                (aggregate / "summary.json").read_text(encoding="utf-8")
            )
            self.assertEqual(summary["Compile@1"], 1.0)
            self.assertEqual(summary["Functional@1"], 1.0)

    def test_snapshot_write_failure_leaves_failed_staging_and_releases_lock(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            _make_quality_repo(root)
            with patch.object(
                evaluate, "_write_snapshot_at", side_effect=OSError("snapshot failed")
            ):
                code, _, stderr = _run_main(
                    root, ["--quality-run-id", "quality_run"]
                )

            aggregates = root / "results" / "aggregates"
            staging = list(aggregates.glob(".quality_run.staging-*"))
            self.assertNotEqual(code, 0)
            self.assertIn("snapshot failed", stderr)
            self.assertFalse((aggregates / "quality_run").exists())
            self.assertFalse((aggregates / ".quality_run.lock").exists())
            self.assertEqual(len(staging), 1)
            failed = json.loads(
                (staging[0] / "status.json").read_text(encoding="utf-8")
            )
            self.assertEqual(failed["status"], "failed")

    def test_snapshot_writer_rejects_unsafe_paths_and_parent_symlinks(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            outside = root / "outside"
            outside.mkdir()
            staging = root / "staging"
            (staging / "inputs" / "baseline").mkdir(parents=True)
            (staging / "inputs" / "baseline" / "generated").symlink_to(
                outside, target_is_directory=True
            )
            staging_fd = os.open(staging, os.O_RDONLY | os.O_DIRECTORY)
            try:
                with self.assertRaises((OSError, ValueError)):
                    evaluate._write_snapshot_at(
                        staging_fd,
                        ("inputs", "baseline", "generated", "task", "compile.json"),
                        b"evidence",
                    )
                with self.assertRaisesRegex(ValueError, "relative safe"):
                    evaluate._write_snapshot_at(
                        staging_fd,
                        ("inputs", "baseline", "..", "escape.json"),
                        b"escape",
                    )
            finally:
                os.close(staging_fd)
            self.assertEqual(list(outside.iterdir()), [])

    def test_reads_config_and_tasks_once_before_publishing(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            _make_quality_repo(root)
            original_read = evaluate._read_regular_file_at
            reads = {"qwen25coder7b.yaml": 0, "tasks.jsonl": 0}

            def tracking_read(directory_fd, components, label):
                if components[-1] in reads:
                    reads[components[-1]] += 1
                return original_read(directory_fd, components, label)

            with patch.object(evaluate, "_read_regular_file_at", tracking_read):
                code, _, stderr = _run_main(
                    root, ["--quality-run-id", "quality_run"]
                )

        self.assertEqual(code, 0, stderr)
        self.assertEqual(reads, {"qwen25coder7b.yaml": 1, "tasks.jsonl": 1})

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

    def test_rejects_status_task_count_mismatch(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            run_dir = _make_quality_repo(root)
            _write_json(run_dir / "status.json", {
                "run_id": "quality_run", "status": "complete", "tasks": 1,
            })

            code, _, stderr = _run_main(root, ["--quality-run-id", "quality_run"])

        self.assertNotEqual(code, 0)
        self.assertRegex(stderr, "status.json tasks.*2")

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

    def test_rejects_mismatched_config_hash(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            run_dir = _make_quality_repo(root)
            metadata_path = run_dir / "metadata.json"
            metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
            metadata["config"]["sha256"] = "0" * 64
            _write_json(metadata_path, metadata)

            code, _, stderr = _run_main(root, ["--quality-run-id", "quality_run"])

        self.assertNotEqual(code, 0)
        self.assertRegex(stderr, "config.*hash.*current")

    def test_rejects_malformed_sanitizer_probe(self):
        probes = (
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
                self.assertRegex(stderr, "sanitizer.*probe")

    def test_rejects_metadata_and_probe_contradictions(self):
        mutations = (
            (False, {"supported": True, "verdict": "supported"}),
            (True, {"supported": True, "verdict": "timeout"}),
            (False, {"supported": False, "verdict": "supported"}),
        )
        for sanitizer_supported, probe in mutations:
            with self.subTest(sanitizer_supported=sanitizer_supported, probe=probe):
                with tempfile.TemporaryDirectory() as temporary:
                    root = Path(temporary)
                    run_dir = _make_quality_repo(root)
                    metadata_path = run_dir / "metadata.json"
                    metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
                    metadata["sanitizer_supported"] = sanitizer_supported
                    metadata["sanitizer_probe"] = probe
                    _write_json(metadata_path, metadata)

                    code, _, stderr = _run_main(
                        root, ["--quality-run-id", "quality_run"]
                    )

                self.assertNotEqual(code, 0)
                self.assertRegex(stderr, "sanitizer.*(agree|verdict)")

    def test_unsupported_sanitizer_publishes_null_metric(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            run_dir = _make_quality_repo(root)
            metadata_path = run_dir / "metadata.json"
            metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
            metadata["sanitizer_supported"] = False
            metadata["sanitizer_probe"] = {
                "supported": False, "verdict": "sanitizer_unsupported",
            }
            _write_json(metadata_path, metadata)
            quality_path = run_dir / "quality_summary.json"
            quality = json.loads(quality_path.read_text(encoding="utf-8"))
            for row in quality["tasks"]:
                row["sanitizer_pass"] = False
                row["sanitizer_verdict"] = "sanitizer_unsupported"
                row["verdict"] = "sanitizer_unsupported"
                row["findings"] = ["sanitizer_unsupported"]
            _write_json(quality_path, quality)

            code, _, stderr = _run_main(root, ["--quality-run-id", "quality_run"])

            self.assertEqual(code, 0, stderr)
            summary = json.loads(
                (root / "results" / "aggregates" / "quality_run" / "summary.json")
                .read_text(encoding="utf-8")
            )
            self.assertEqual(summary["WarningFree@1"], 1.0)
            self.assertFalse(summary["sanitizer_available"])
            self.assertEqual(summary["sanitizer_tasks"], 0)
            self.assertIsNone(summary["SanitizerPass@1"])

    def test_rejects_sanitizer_rows_that_contradict_availability(self):
        cases = (False, True)
        for sanitizer_available in cases:
            with self.subTest(sanitizer_available=sanitizer_available):
                with tempfile.TemporaryDirectory() as temporary:
                    root = Path(temporary)
                    run_dir = _make_quality_repo(root)
                    metadata_path = run_dir / "metadata.json"
                    metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
                    quality_path = run_dir / "quality_summary.json"
                    quality = json.loads(quality_path.read_text(encoding="utf-8"))
                    if not sanitizer_available:
                        metadata["sanitizer_supported"] = False
                        metadata["sanitizer_probe"] = {
                            "supported": False,
                            "verdict": "sanitizer_unsupported",
                        }
                    else:
                        for row in quality["tasks"]:
                            row["sanitizer_pass"] = False
                            row["sanitizer_verdict"] = "sanitizer_unsupported"
                            row["verdict"] = "sanitizer_unsupported"
                            row["findings"] = ["sanitizer_unsupported"]
                    _write_json(metadata_path, metadata)
                    _write_json(quality_path, quality)

                    code, _, stderr = _run_main(
                        root, ["--quality-run-id", "quality_run"]
                    )

                self.assertNotEqual(code, 0)
                self.assertRegex(stderr, "sanitizer.*(available|unsupported)")

    def test_rejects_impossible_baseline_test_counts(self):
        cases = (
            {"passed": True, "total": 1},
            {"passed": -1, "total": 1},
            {"passed": 2, "total": 1},
            {"passed": 1, "total": 2},
        )
        for result_update in cases:
            with self.subTest(result_update=result_update):
                with tempfile.TemporaryDirectory() as temporary:
                    root = Path(temporary)
                    _make_quality_repo(root)
                    result_path = root / "results" / "task_a.json"
                    result = json.loads(result_path.read_text(encoding="utf-8"))
                    result.update(result_update)
                    _write_json(result_path, result)

                    code, _, stderr = _run_main(
                        root, ["--quality-run-id", "quality_run"]
                    )

                self.assertNotEqual(code, 0)
                self.assertRegex(stderr, "task_a.*(passed|total|test count)")

    def test_rejects_quality_row_verdict_boolean_contradictions(self):
        mutations = (
            {"warning_free": False},
            {"sanitizer_pass": False},
            {"verdict": "strict_warning"},
            {"findings": ["strict_warning"]},
        )
        for mutation in mutations:
            with self.subTest(mutation=mutation):
                with tempfile.TemporaryDirectory() as temporary:
                    root = Path(temporary)
                    run_dir = _make_quality_repo(root)
                    quality_path = run_dir / "quality_summary.json"
                    quality = json.loads(quality_path.read_text(encoding="utf-8"))
                    quality["tasks"][0].update(mutation)
                    _write_json(quality_path, quality)

                    code, _, stderr = _run_main(
                        root, ["--quality-run-id", "quality_run"]
                    )

                self.assertNotEqual(code, 0)
                self.assertRegex(stderr, "task_a.*(warning_free|sanitizer_pass|verdict|findings)")

    def test_rejects_child_artifact_symlink(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            run_dir = _make_quality_repo(root)
            outside = root / "outside-status.json"
            (run_dir / "status.json").rename(outside)
            (run_dir / "status.json").symlink_to(outside)

            code, _, stderr = _run_main(root, ["--quality-run-id", "quality_run"])

        self.assertNotEqual(code, 0)
        self.assertRegex(stderr, "status.json.*(symlink|regular|nofollow)")

    def test_directory_replacement_after_open_does_not_redirect_artifact_reads(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            run_dir = _make_quality_repo(root)
            moved_run = run_dir.parent / "pinned_original"
            original_read = evaluate._read_run_artifact

            def replace_after_status(directory_fd, name):
                result = original_read(directory_fd, name)
                if name == "status.json":
                    run_dir.rename(moved_run)
                    run_dir.mkdir()
                    _write_json(run_dir / "metadata.json", {"run_id": "attacker"})
                return result

            with patch.object(evaluate, "_read_run_artifact", replace_after_status):
                code, _, stderr = _run_main(
                    root, ["--quality-run-id", "quality_run"]
                )

            summary_path = (
                root / "results" / "aggregates" / "quality_run" / "summary.json"
            )

            self.assertEqual(code, 0, stderr)
            self.assertTrue(summary_path.is_file())

    def test_rejects_partial_or_malformed_quality_coverage(self):
        for quality_rows, message in (
            ([{"task_id": "task_a", "warning_free": True, "sanitizer_pass": True}], "missing.*task_b"),
            ([
                {
                    "task_id": "task_a", "warning_free": True,
                    "sanitizer_pass": True, "strict_verdict": "pass",
                    "sanitizer_verdict": "pass", "verdict": "pass", "findings": [],
                },
                {
                    "task_id": "task_b", "warning_free": "true",
                    "sanitizer_pass": True, "strict_verdict": "pass",
                    "sanitizer_verdict": "pass", "verdict": "pass", "findings": [],
                },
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

    def test_refuses_to_overwrite_existing_aggregate(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            _make_quality_repo(root)
            summary_path = root / "results" / "aggregates" / "quality_run" / "summary.json"
            summary_path.parent.mkdir(parents=True)
            summary_path.write_bytes(b"existing summary sentinel\n")

            code, _, stderr = _run_main(root, ["--quality-run-id", "quality_run"])

            self.assertNotEqual(code, 0)
            self.assertRegex(stderr, "aggregate.*already exists")
            self.assertEqual(summary_path.read_bytes(), b"existing summary sentinel\n")

    def test_refuses_aggregate_root_symlink_escape(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            _make_quality_repo(root)
            outside = root / "outside-aggregates"
            outside.mkdir()
            aggregate_link = root / "results" / "aggregates"
            aggregate_link.symlink_to(outside, target_is_directory=True)

            code, _, stderr = _run_main(root, ["--quality-run-id", "quality_run"])

            self.assertNotEqual(code, 0)
            self.assertRegex(stderr, "aggregate.*(symlink|escapes)")
            self.assertFalse((outside / "quality_run").exists())

    def test_aggregate_root_swap_after_pin_cannot_redirect_publication(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            _make_quality_repo(root)
            aggregate_root = root / "results" / "aggregates"
            pinned_original = root / "results" / "pinned-aggregates"
            outside = root / "outside-aggregates"
            outside.mkdir()
            original_open = os.open
            swapped = False

            def swapping_open(path, flags, *args, **kwargs):
                nonlocal swapped
                descriptor = original_open(path, flags, *args, **kwargs)
                if (
                    not swapped
                    and kwargs.get("dir_fd") is not None
                    and path == "aggregates"
                    and flags & getattr(os, "O_DIRECTORY", 0)
                ):
                    aggregate_root.rename(pinned_original)
                    aggregate_root.symlink_to(outside, target_is_directory=True)
                    swapped = True
                return descriptor

            with patch.object(evaluate.os, "open", swapping_open):
                code, _, stderr = _run_main(
                    root, ["--quality-run-id", "quality_run"]
                )

            self.assertTrue(swapped, "aggregate root was never pinned")
            self.assertNotEqual(code, 0)
            self.assertRegex(stderr, "aggregate root.*(changed|symlink)")
            self.assertFalse((outside / "quality_run").exists())
            self.assertFalse((outside / "summary.json").exists())

    def test_cooperating_publisher_lock_refuses_same_run(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            _make_quality_repo(root)
            aggregate_root = root / "results" / "aggregates"
            aggregate_root.mkdir()
            lock_path = aggregate_root / ".quality_run.lock"
            lock_path.write_bytes(b"existing publisher\n")

            code, _, stderr = _run_main(root, ["--quality-run-id", "quality_run"])

            self.assertNotEqual(code, 0)
            self.assertRegex(stderr, "aggregate.*(lock|progress)")
            self.assertEqual(lock_path.read_bytes(), b"existing publisher\n")
            self.assertFalse((aggregate_root / "quality_run").exists())

    def test_publication_failure_leaves_failed_staging_and_no_final_aggregate(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            _make_quality_repo(root)
            with patch.object(
                evaluate,
                "_rename_directory_noreplace",
                side_effect=OSError("publish failed"),
            ):
                code, _, stderr = _run_main(
                    root, ["--quality-run-id", "quality_run"]
                )

            aggregates = root / "results" / "aggregates"
            final_dir = aggregates / "quality_run"
            staging = list(aggregates.glob(".quality_run.staging-*"))

            self.assertNotEqual(code, 0)
            self.assertIn("publish failed", stderr)
            self.assertFalse(final_dir.exists())
            self.assertEqual(len(staging), 1)
            failed_status = json.loads(
                (staging[0] / "status.json").read_text(encoding="utf-8")
            )
            self.assertEqual(failed_status["status"], "failed")

    def test_staging_path_swap_cannot_publish_replacement_directory(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            _make_quality_repo(root)
            original_publish = evaluate._rename_directory_noreplace
            swapped = {"value": False}

            def swap_then_publish(root_fd, source, destination):
                if destination != "quality_run":
                    return original_publish(root_fd, source, destination)
                hidden = f"{source}.legitimate"
                os.rename(source, hidden, src_dir_fd=root_fd, dst_dir_fd=root_fd)
                os.mkdir(source, mode=0o700, dir_fd=root_fd)
                replacement_fd = os.open(
                    source, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW,
                    dir_fd=root_fd,
                )
                try:
                    marker_fd = os.open(
                        "replacement-marker",
                        os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                        0o600,
                        dir_fd=replacement_fd,
                    )
                    os.close(marker_fd)
                finally:
                    os.close(replacement_fd)
                swapped["value"] = True
                return original_publish(root_fd, source, destination)

            with patch.object(
                evaluate, "_rename_directory_noreplace", side_effect=swap_then_publish
            ):
                code, _, stderr = _run_main(
                    root, ["--quality-run-id", "quality_run"]
                )

            aggregates = root / "results" / "aggregates"
            self.assertTrue(swapped["value"])
            self.assertNotEqual(code, 0)
            self.assertRegex(stderr, "staging.*(identity|replaced|changed)")
            self.assertFalse((aggregates / "quality_run").exists())
            legitimate = list(aggregates.glob(".quality_run.staging-*.legitimate"))
            self.assertEqual(len(legitimate), 1)
            self.assertTrue((legitimate[0] / "summary.json").is_file())
            self.assertEqual(
                json.loads((legitimate[0] / "status.json").read_text())["status"],
                "failed",
            )
            quarantined = list(aggregates.glob(".quality_run.rejected-*"))
            self.assertEqual(len(quarantined), 1)
            self.assertTrue((quarantined[0] / "replacement-marker").is_file())

    def test_atomic_publication_never_overwrites_concurrent_final_target(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            _make_quality_repo(root)
            original_publish = evaluate._rename_directory_noreplace

            def create_target_then_publish(root_fd, source, destination):
                if destination != "quality_run":
                    return original_publish(root_fd, source, destination)
                os.mkdir(destination, mode=0o700, dir_fd=root_fd)
                target_fd = os.open(
                    destination, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW,
                    dir_fd=root_fd,
                )
                try:
                    marker_fd = os.open(
                        "concurrent-marker",
                        os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                        0o600,
                        dir_fd=target_fd,
                    )
                    os.close(marker_fd)
                finally:
                    os.close(target_fd)
                return original_publish(root_fd, source, destination)

            with patch.object(
                evaluate,
                "_rename_directory_noreplace",
                side_effect=create_target_then_publish,
            ):
                code, _, stderr = _run_main(
                    root, ["--quality-run-id", "quality_run"]
                )

            target = root / "results" / "aggregates" / "quality_run"
            self.assertNotEqual(code, 0)
            self.assertRegex(stderr, "exist|publish")
            self.assertEqual({path.name for path in target.iterdir()}, {"concurrent-marker"})

    def test_initial_staging_write_failure_cleans_unmarked_directory(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            _make_quality_repo(root)

            with patch.object(
                evaluate, "_write_json_at_atomic",
                side_effect=OSError("initial write failed"),
            ):
                code, _, stderr = _run_main(
                    root, ["--quality-run-id", "quality_run"]
                )

            aggregates = root / "results" / "aggregates"
            staging = list(aggregates.glob(".quality_run.staging-*"))

            self.assertNotEqual(code, 0)
            self.assertIn("initial write failed", stderr)
            self.assertEqual(staging, [])

    def test_staging_open_failure_cleans_directory_and_lock(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            _make_quality_repo(root)
            original_open = os.open

            def fail_staging_open(path, flags, *args, **kwargs):
                if (
                    str(path).startswith(".quality_run.staging-")
                    and kwargs.get("dir_fd") is not None
                    and flags & getattr(os, "O_DIRECTORY", 0)
                ):
                    raise OSError("staging open failed")
                return original_open(path, flags, *args, **kwargs)

            with patch.object(evaluate.os, "open", fail_staging_open):
                code, _, stderr = _run_main(
                    root, ["--quality-run-id", "quality_run"]
                )

            aggregates = root / "results" / "aggregates"

            self.assertNotEqual(code, 0)
            self.assertIn("staging open failed", stderr)
            self.assertEqual(list(aggregates.glob(".quality_run.staging-*")), [])
            self.assertFalse((aggregates / ".quality_run.lock").exists())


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
        self.assertTrue(summary["sanitizer_available"])
        self.assertEqual(summary["sanitizer_tasks"], 1)
        self.assertEqual(summary["SanitizerPass@1"], 1.0)

    def test_unsupported_sanitizer_has_no_rate_or_denominator(self):
        rows = [{
            "id": "a", "category": "a", "compile": "1", "functional": "1",
            "passed": 1, "total": 1, "error_type": "pass",
        }]

        summary = summarize_rows(rows, {
            "a": {"warning_free": True, "sanitizer_pass": False},
        }, sanitizer_available=False)

        self.assertEqual(summary["WarningFree@1"], 1.0)
        self.assertFalse(summary["sanitizer_available"])
        self.assertEqual(summary["sanitizer_tasks"], 0)
        self.assertIsNone(summary["SanitizerPass@1"])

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
        self.assertTrue(summary["sanitizer_available"])
        self.assertEqual(summary["sanitizer_tasks"], 0)
        self.assertEqual(summary["SanitizerPass@1"], 0)


if __name__ == "__main__":
    unittest.main()

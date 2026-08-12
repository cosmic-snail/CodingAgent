"""Tests for the portable experiment declaration."""
import hashlib
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "src"))

from experiment_kernel import SchemaError, canonical_json  # noqa: E402
from experiment_kernel.spec import load_experiment_spec  # noqa: E402


FIXTURE = REPO / "tests" / "fixtures" / "experiment_kernel" / "experiment.yaml"


class ExperimentSpecTests(unittest.TestCase):
    def load(self, text):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "experiment.yaml"
            path.write_text(text, encoding="utf-8")
            return load_experiment_spec(path)

    def test_loads_portable_fixture_as_immutable_spec_with_raw_digest(self):
        raw = FIXTURE.read_bytes()
        spec = load_experiment_spec(FIXTURE)
        self.assertEqual(spec.domain_profile, "safe_c/v1")
        self.assertEqual(spec.targets.generation, "generation_current")
        self.assertEqual(spec.training_plan, None)
        self.assertEqual(spec.source_digest, "sha256:" + hashlib.sha256(raw).hexdigest())
        with self.assertRaises((AttributeError, TypeError)):
            spec.targets.generation = "other"

    def test_rejects_unknown_field_and_non_v1_version(self):
        source = FIXTURE.read_text()
        for replacement in ("unknown: value\n", "schema_version: 2\n"):
            text = replacement + source if replacement.startswith("unknown") else source.replace("schema_version: 1", replacement.strip())
            with self.subTest(text=text), self.assertRaises(SchemaError):
                self.load(text)

    def test_rejects_overlapping_non_null_splits(self):
        with self.assertRaises(SchemaError):
            self.load(FIXTURE.read_text().replace("development: pilot", "development: test"))

    def test_requires_generation_and_evaluation_targets(self):
        for target in ("generation", "evaluation"):
            with self.subTest(target=target), self.assertRaises(SchemaError):
                self.load(FIXTURE.read_text().replace("  {}: {}_current".format(target, target), "  {}: null".format(target)))

    def test_training_plan_and_training_target_are_present_or_absent_together(self):
        source = FIXTURE.read_text()
        with self.assertRaises(SchemaError):
            self.load(source.replace("  training: null", "  training: trainer_current"))
        with self.assertRaises(SchemaError):
            self.load(source.replace("training_plan: null", "training_plan: train_plan/v1"))

    def test_artifact_policy_is_a_strict_logical_store_declaration(self):
        self.assertEqual(load_experiment_spec(FIXTURE).artifact_policy["store"], "local_evidence")
        with self.assertRaises(SchemaError):
            self.load(FIXTURE.read_text().replace("  store: local_evidence", "  store: local_evidence\n  retention: forever"))

    def test_rejects_remote_or_deployment_literals_recursively(self):
        cases = (
            "host: 100.126.190.58",
            "targets:\n  generation: https://example.test/worker\n  evaluation: evaluation_current\n  training: null",
            "artifact_policy:\n  store: /private/evidence",
            "targets:\n  generation: generation_current\n  evaluation: evaluation_current\n  training: null\n  nested:\n    endpoint: ssh://alice@host",
        )
        for addition in cases:
            with self.subTest(addition=addition), self.assertRaises(SchemaError):
                self.load(FIXTURE.read_text() + addition + "\n")

    def test_rejects_duplicate_yaml_keys_before_overwrite(self):
        duplicate = FIXTURE.read_text().replace(
            "targets:\n", "targets:\n  generation: https://forbidden.example\n",
        )
        with self.assertRaises(SchemaError):
            self.load(duplicate)

    def test_rejects_recursive_yaml_alias_as_schema_error(self):
        source = FIXTURE.read_text().replace(
            "artifact_policy:\n  store: local_evidence",
            "artifact_policy: &policy\n  store: local_evidence\n  loop: *policy",
        )
        with self.assertRaises(SchemaError):
            self.load(source)

    def test_rejects_deep_yaml_sequence_as_schema_error(self):
        nested = "[" * 1200 + "null" + "]" * 1200
        source = FIXTURE.read_text().replace("artifact_policy:\n  store: local_evidence", "artifact_policy: " + nested)
        with self.assertRaises(SchemaError):
            self.load(source)

    def test_raw_byte_changes_change_source_digest(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "experiment.yaml"
            raw = FIXTURE.read_bytes()
            path.write_bytes(raw)
            first = load_experiment_spec(path).source_digest
            path.write_bytes(raw + b"\n")
            self.assertNotEqual(first, load_experiment_spec(path).source_digest)

    def test_canonical_serialization_contains_no_deployment_literal(self):
        rendered = canonical_json(load_experiment_spec(FIXTURE).to_dict())
        for forbidden in ("100.", "http://", "https://", "ssh://", "/Users/", "host"):
            self.assertNotIn(forbidden, rendered)


if __name__ == "__main__":
    unittest.main()

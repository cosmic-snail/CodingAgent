"""Tests for benchmark functional verdict aggregation."""
import sys
import unittest
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "src"))

from evaluate import is_functional_pass


class FunctionalPassTests(unittest.TestCase):
    def test_only_pass_verdict_with_all_cases_passing_is_functional(self):
        self.assertTrue(is_functional_pass("pass", 2, 2))
        self.assertFalse(is_functional_pass("unexpected_output", 2, 2))


if __name__ == "__main__":
    unittest.main()

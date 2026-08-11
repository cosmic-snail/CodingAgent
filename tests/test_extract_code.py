"""Tests for extracting C code from model output."""
import sys
import unittest
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT))

from src.extract_code import extract_c_code


class ExtractCCodeTests(unittest.TestCase):
    def test_prefers_later_c_block_over_earlier_untagged_block(self):
        text = "```\nint f(void) { return 0; }\n```\n```c\nint f(void) { return 1; }\n```"

        self.assertEqual(extract_c_code(text), "int f(void) { return 1; }")

    def test_uses_untagged_fenced_block_as_second_choice(self):
        text = "```python\nreturn 0\n```\n```\nint f(void) { return 2; }\n```"

        self.assertEqual(extract_c_code(text), "int f(void) { return 2; }")

    def test_falls_back_to_trimmed_whole_text(self):
        text = "  int f(void) { return 3; }  \n"

        self.assertEqual(extract_c_code(text), "int f(void) { return 3; }")

    def test_empty_string_returns_empty_string(self):
        self.assertEqual(extract_c_code(""), "")

    def test_accepts_crlf_fence_string(self):
        text = "```c\r\nint f(void) { return 4; }\r\n```"

        self.assertEqual(extract_c_code(text), "int f(void) { return 4; }")

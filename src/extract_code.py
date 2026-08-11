"""Extract C code from LLM output text.

Strategy (in order):
1. First fenced code block tagged ```c or ```C
2. First fenced code block with no language tag
3. Fallback: whole text (trimmed)
"""
import re
import sys

FENCE_RE = re.compile(r"```([a-zA-Z]*)\r?\n(.*?)```", re.DOTALL)


def extract_c_code(text: str) -> str:
    """Return the best-guess C code extracted from `text`."""
    if not text:
        return ""

    blocks = FENCE_RE.findall(text)
    for lang, code in blocks:
        if lang.strip().lower() == "c":
            return code.strip()

    for lang, code in blocks:
        if not lang.strip():
            return code.strip()

    # Fallback: no fenced block found
    return text.strip()


def extract_and_save(text: str) -> str:
    code = extract_c_code(text)
    return code


if __name__ == "__main__":
    if len(sys.argv) != 2:
        print("usage: python extract_code.py <raw_output_file>", file=sys.stderr)
        sys.exit(2)
    with open(sys.argv[1], encoding="utf-8") as f:
        raw = f.read()
    print(extract_c_code(raw))

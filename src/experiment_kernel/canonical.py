"""Canonical JSON encoding and content digests."""
from __future__ import annotations

import hashlib
import json
from typing import Any


def canonical_json(value: Any) -> str:
    """Return deterministic UTF-8 JSON text, terminated by one newline."""
    try:
        return json.dumps(
            value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
        ) + "\n"
    except (TypeError, ValueError) as exc:
        raise ValueError("value is not valid JSON") from exc


def sha256_digest(value: Any) -> str:
    """Return the prefixed SHA-256 digest of canonical JSON."""
    return "sha256:" + hashlib.sha256(canonical_json(value).encode("utf-8")).hexdigest()

"""Canonical JSON encoding and content digests."""
from __future__ import annotations

import hashlib
import json
from typing import Any


def canonical_bytes(value: Any) -> bytes:
    """Return deterministic UTF-8 JSON bytes, terminated by one newline."""
    try:
        return (json.dumps(
            value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
        ) + "\n").encode("utf-8")
    except (TypeError, ValueError) as exc:
        raise ValueError("value is not valid JSON") from exc


def canonical_json(value: Any) -> str:
    """Return :func:`canonical_bytes` decoded as UTF-8 text."""
    return canonical_bytes(value).decode("utf-8")


def canonical_digest(value: Any) -> str:
    """Return the prefixed SHA-256 digest of canonical JSON."""
    return "sha256:" + hashlib.sha256(canonical_bytes(value)).hexdigest()


sha256_digest = canonical_digest

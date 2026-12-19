"""Item 24 blob identity. CRLF checkout bytes are not a source change."""

from __future__ import annotations

import hashlib
from pathlib import Path

_SOURCE = Path(__file__).parents[2] / "src" / "swingtrade" / "alpaca_paper.py"
_TESTS = Path(__file__).parents[2] / "tests" / "unit" / "test_alpaca_paper.py"
_SOURCE_BLOB = "4342e4bcad80eb823aa8a377447205f43f6eda6f"
_TESTS_BLOB = "d30bae879028b6683100d670b3a15f8f0f70a587"


def _blob(payload: bytes) -> str:
    normalized = payload.replace(b"\r\n", b"\n")
    prefix = f"blob {len(normalized)}\0".encode()
    return hashlib.sha1(prefix + normalized).hexdigest()


def test_item24_blobs_match_after_crlf_normalization() -> None:
    assert _blob(_SOURCE.read_bytes()) == _SOURCE_BLOB
    assert _blob(_TESTS.read_bytes()) == _TESTS_BLOB


def test_crlf_copy_keeps_the_pinned_blob_and_an_edit_does_not(tmp_path: Path) -> None:
    original = _SOURCE.read_bytes().replace(b"\r\n", b"\n")
    crlf = tmp_path / "alpaca_paper.py"
    crlf.write_bytes(original.replace(b"\n", b"\r\n"))
    assert _blob(crlf.read_bytes()) == _SOURCE_BLOB
    edited = tmp_path / "edited.py"
    edited.write_bytes(original + b"\n")
    assert _blob(edited.read_bytes()) != _SOURCE_BLOB

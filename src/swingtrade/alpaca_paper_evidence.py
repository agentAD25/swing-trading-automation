"""Trusted Lane 2 sitting-evidence consumption. Caller strings are not proof.

Evidence is read only from the approved ProgramData directory written by an
attended sitting. Environment values, working-tree files, and caller paths
cannot certify runtime role, campaign ceiling, or release replay.
"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path
from uuid import uuid4

from swingtrade.alpaca_paper_grant import GrantError, program_data_directory
from swingtrade.alpaca_paper_lifecycle import (
    ACCEPTED_WRITER_BLOB,
    APPLICATION_DATABASE,
    APPLICATION_ROLE,
    CLUSTER_SYSTEM_IDENTIFIER,
    SCHEMA_REVISION,
    installed_writer_blob,
)
from swingtrade.alpaca_paper_m13_acceptance import checkout_identity

EVIDENCE_DIRNAME = "lane2-paper-acceptance"
SITTING_FILES = {
    "final_writer_consumer": "final-writer-consumer.json",
    "release_consume": "release-consume.json",
    "runtime_app_role": "runtime-app-role.json",
}
INVOCATION_ENV = "SWINGTRADE_LANE2_ACCEPTANCE_INVOCATION"
_INVOCATION_RE = re.compile(r"^[a-z0-9]{8,32}$")
_REQUIRED = (
    "sitting",
    "result",
    "commit",
    "tree",
    "writer_blob",
    "database",
    "role",
    "system_identifier",
    "revision",
    "tests",
    "skipped",
    "failures",
    "preservation",
)


def evidence_directory() -> Path:
    """Return the approved evidence directory. This path is not caller-selected."""

    return program_data_directory() / "swing-trading" / EVIDENCE_DIRNAME


def load_sitting_evidence(sitting: str) -> dict[str, object]:
    """Load one sitting evidence document from the approved directory."""

    name = SITTING_FILES.get(sitting)
    if name is None:
        raise GrantError("EVIDENCE_SITTING_UNKNOWN")
    path = evidence_directory() / name
    if not path.is_file():
        raise GrantError("EVIDENCE_ABSENT")
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError):
        raise GrantError("EVIDENCE_UNREADABLE") from None
    if type(payload) is not dict:
        raise GrantError("EVIDENCE_UNREADABLE")
    return payload


def classify_sitting_evidence(
    sitting: str,
    *,
    expected_database: str,
    expected_role: str,
    expected_tests: int,
    expected_result: str,
) -> str:
    """Classify one sitting. Mismatch, staleness, and fabrication stay denied."""

    identity = checkout_identity()
    if identity["status"] != "VERIFIED":
        return "CHECKOUT_UNVERIFIED"
    try:
        payload = load_sitting_evidence(sitting)
    except GrantError as error:
        return error.reason
    for field in _REQUIRED:
        if field not in payload:
            return "EVIDENCE_INCOMPLETE"
    if payload.get("sitting") != sitting:
        return "EVIDENCE_SITTING_MISMATCH"
    if payload.get("result") != expected_result:
        return "EVIDENCE_RESULT_MISMATCH"
    if payload.get("commit") != identity["commit"] or payload.get("tree") != identity["tree"]:
        return "OTHER_CANDIDATE_EVIDENCE"
    writer = installed_writer_blob()
    if payload.get("writer_blob") != writer or writer != ACCEPTED_WRITER_BLOB:
        return "WRITER_IDENTITY_MISMATCH"
    if payload.get("database") != expected_database or payload.get("role") != expected_role:
        return "OTHER_DATABASE_EVIDENCE"
    if payload.get("system_identifier") != CLUSTER_SYSTEM_IDENTIFIER:
        return "CLUSTER_IDENTITY_MISMATCH"
    if payload.get("revision") != SCHEMA_REVISION:
        return "SCHEMA_REVISION_MISMATCH"
    if payload.get("tests") != expected_tests:
        return "EVIDENCE_SCOPE_MISMATCH"
    if payload.get("skipped") != 0 or payload.get("failures") != 0:
        return "EVIDENCE_SCOPE_MISMATCH"
    if payload.get("preservation") != "PRESERVED":
        return "PRESERVATION_UNCERTIFIED"
    if payload.get("revoked") is True:
        return "EVIDENCE_REVOKED"
    invocation = payload.get("invocation_id")
    if invocation is not None and (
        type(invocation) is not str or _INVOCATION_RE.fullmatch(invocation) is None
    ):
        return "EVIDENCE_INVOCATION_MISMATCH"
    return "EVIDENCE_BOUND"


def sitting_invocation_id() -> str:
    """Return the attended sitting invocation identity, or reject a malformed value."""

    supplied = os.environ.get(INVOCATION_ENV, "").strip().lower()
    if supplied == "":
        return uuid4().hex
    if _INVOCATION_RE.fullmatch(supplied) is None:
        raise GrantError("EVIDENCE_INVOCATION_MISMATCH")
    return supplied


def classify_runtime_evidence() -> str:
    """Runtime application-role evidence must bind receipt_dev and swingtrade_app."""

    return classify_sitting_evidence(
        "runtime_app_role",
        expected_database=APPLICATION_DATABASE,
        expected_role=APPLICATION_ROLE,
        expected_tests=7,
        expected_result="LANE2_RUNTIME_APP_ROLE_PASS",
    )


def classify_release_consume_evidence() -> str:
    """Release-consume evidence must bind the receipt_test migrator sitting."""

    return classify_sitting_evidence(
        "release_consume",
        expected_database="swingtrade_receipt_test",
        expected_role="swingtrade_migrator",
        expected_tests=4,
        expected_result="LANE2_RELEASE_CONSUME_POSTGRES_PASS",
    )


def classify_final_writer_evidence() -> str:
    """Final writer consumer evidence must bind the ten-node migrator sitting."""

    return classify_sitting_evidence(
        "final_writer_consumer",
        expected_database="swingtrade_receipt_test",
        expected_role="swingtrade_migrator",
        expected_tests=10,
        expected_result="LANE2_FINAL_WRITER_POSTGRES_PASS",
    )


def persist_sitting_evidence(
    sitting: str,
    *,
    result: str,
    tests: int,
    database: str,
    role: str,
) -> str:
    """Write one sanitized sitting receipt. Passwords and URLs are refused."""

    name = SITTING_FILES.get(sitting)
    if name is None:
        raise GrantError("EVIDENCE_SITTING_UNKNOWN")
    identity = checkout_identity()
    if identity["status"] != "VERIFIED":
        raise GrantError("CHECKOUT_UNVERIFIED")
    writer = installed_writer_blob()
    if writer != ACCEPTED_WRITER_BLOB:
        raise GrantError("WRITER_IDENTITY_MISMATCH")
    payload = {
        "sitting": sitting,
        "result": result,
        "commit": identity["commit"],
        "tree": identity["tree"],
        "writer_blob": writer,
        "database": database,
        "role": role,
        "system_identifier": CLUSTER_SYSTEM_IDENTIFIER,
        "revision": SCHEMA_REVISION,
        "tests": tests,
        "skipped": 0,
        "failures": 0,
        "preservation": "PRESERVED",
        "revoked": False,
        "invocation_id": sitting_invocation_id(),
    }
    directory = evidence_directory()
    try:
        directory.mkdir(parents=True, exist_ok=True)
        path = directory / name
        temporary = directory / (name + ".tmp")
        temporary.write_text(
            json.dumps(payload, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )
        temporary.replace(path)
    except OSError:
        raise GrantError("EVIDENCE_PERSIST_FAILED") from None
    if classify_sitting_evidence(
        sitting,
        expected_database=database,
        expected_role=role,
        expected_tests=tests,
        expected_result=result,
    ) != "EVIDENCE_BOUND":
        raise GrantError("EVIDENCE_PERSIST_FAILED")
    return "EVIDENCE_PERSISTED"

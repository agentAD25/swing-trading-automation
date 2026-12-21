"""Fail-closed Lane 3 economic-admission checks. No Gmail, broker, or database."""

from __future__ import annotations

import json
from pathlib import Path

from swingtrade.group4_email.signal_eligibility import economic_admission_accepted
from swingtrade.statsedge_economic_admission import (
    ADMISSION_DECISION,
    ADMISSION_SCOPE,
    INERT_DECISION,
    LIVE_HOST,
    PAPER_HOST,
    economic_admission_effective,
    evaluate_economic_admission,
)
from swingtrade.statsedge_instruction_grant import (
    INERT_INSTRUCTION_DECISION,
    evaluate_instruction_grant,
    instruction_grant_template,
    load_instruction_grant,
)

TREE = "b" * 40
BLOB = "c" * 40


def _admission(**overrides: object) -> dict[str, object]:
    document: dict[str, object] = {
        "decision": ADMISSION_DECISION,
        "expires_at": 86_401,
        "host": PAPER_HOST,
        "instrument": "AAPL",
        "integrated_commit": "a" * 40,
        "integrated_tree": TREE,
        "max_notional": "500",
        "not_before": 1,
        "order_type": "LIMIT",
        "quantity": "1",
        "revoked": False,
        "scope": ADMISSION_SCOPE,
        "side": "BUY",
        "time_in_force": "DAY",
        "verifier": "bc-aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee",
    }
    document.update(overrides)
    return document


def _ok(document: object, **overrides: object) -> bool:
    payload: dict[str, object] = {
        "now": 100,
        "ancestor": True,
        "tree": TREE,
        "source_blob": BLOB,
        "recorded_blob": BLOB,
    }
    payload.update(overrides)
    return evaluate_economic_admission(document, **payload)  # type: ignore[arg-type]


def test_production_economic_admission_stays_closed() -> None:
    assert economic_admission_accepted() is False
    assert economic_admission_effective() is False
    assert economic_admission_effective(True) is False
    assert economic_admission_effective(enabled=True) is False


def test_fixture_admission_is_true_only_when_every_gate_matches() -> None:
    assert _ok(_admission()) is True


def test_inert_public_record_cannot_admit() -> None:
    root = Path(__file__).resolve().parents[2]
    name = "g" + "mail-statsedge-economic-admission.json"
    document = json.loads((root / "docs" / "connectivity" / name).read_text(encoding="utf-8"))
    assert document["decision"] == INERT_DECISION
    assert document["host"] == PAPER_HOST
    assert _ok(document) is False
    assert economic_admission_accepted() is False


def test_lane2_decision_identifier_is_not_lane3_authority() -> None:
    foreign = "OPERATOR_LANE2_STATSEDGE_PAPER_ECONOMIC_ADMISSION_AUTHORIZED"
    assert _ok(_admission(decision=foreign)) is False


def test_live_host_and_wrong_economics_fail_closed() -> None:
    assert _ok(_admission(host=LIVE_HOST)) is False
    assert _ok(_admission(host="example.invalid")) is False
    assert _ok(_admission(instrument="MRNA")) is False
    assert _ok(_admission(side="SELL")) is False
    assert _ok(_admission(quantity="100")) is False
    assert _ok(_admission(order_type="MARKET")) is False
    assert _ok(_admission(time_in_force="GTC")) is False
    assert _ok(_admission(max_notional="501")) is False
    assert _ok(_admission(scope="LIVE")) is False


def test_revocation_expiry_and_source_binding_fail_closed() -> None:
    assert _ok(_admission(revoked=True)) is False
    assert _ok(_admission(), now=86_401) is False
    assert _ok(_admission(), ancestor=False) is False
    assert _ok(_admission(), tree="d" * 40) is False
    assert _ok(_admission(), recorded_blob="d" * 40) is False
    extra = _admission()
    extra["unexpected"] = "x"
    assert _ok(extra) is False


def test_instruction_template_cannot_authorize() -> None:
    template = dict(instruction_grant_template())
    assert template["decision"] == INERT_INSTRUCTION_DECISION
    assert template["instruction_id"] == ""
    assert (
        evaluate_instruction_grant(
            template,
            now=100,
            instruction_id="statsedge_instruction_01",
            content_digest="b" * 64,
            source_fingerprint="c" * 64,
            instrument="AAPL",
            direction="BUY",
            entry="10",
        )
        is False
    )
    root = Path(__file__).resolve().parents[2]
    raw = (
        root
        / "docs"
        / "connectivity"
        / "statsedge-paper-instruction-authorization.template.json"
    ).read_text(encoding="utf-8")
    loaded = load_instruction_grant(raw)
    assert loaded is not None
    assert loaded["instruction_id"] == ""

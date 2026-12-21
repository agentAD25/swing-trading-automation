"""Premarket readiness. This module never submits an order."""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime

from swingtrade.alpaca_paper_campaign import inspect_installed_publication
from swingtrade.alpaca_paper_campaign_continuation import require_continuation_before_expiry
from swingtrade.alpaca_paper_durable_recovery import recovery_decision
from swingtrade.alpaca_paper_evidence import (
    classify_final_writer_evidence,
    classify_release_consume_evidence,
    classify_runtime_evidence,
)
from swingtrade.alpaca_paper_grant import PRODUCTION_PUBLIC_MODULUS, GrantError
from swingtrade.alpaca_paper_lifecycle import installed_writer_blob, require_accepted_writer
from swingtrade.alpaca_paper_m13_acceptance import checkout_identity
from swingtrade.alpaca_paper_market_calendar import classify_market_window, runtime_available
from swingtrade.alpaca_paper_runtime_custody import (
    APP_RUNTIME_PASSWORD_TARGET,
    custody_available,
)
from swingtrade.alpaca_paper_standing_authorization import load_standing_authorization

Probe = Callable[[], str]


def evaluate_premarket_readiness(
    *,
    now: datetime | None = None,
    probes: dict[str, Probe] | None = None,
    consume_classes: list[str] | None = None,
) -> dict[str, object]:
    """Return one readiness classification. Failure reasons stay actionable."""

    current = datetime.now(UTC) if now is None else now
    failures: list[str] = []
    identity = checkout_identity()
    if identity.get("status") != "VERIFIED":
        failures.append("CHECKOUT_UNVERIFIED")
    try:
        require_accepted_writer()
    except GrantError as error:
        failures.append(error.reason)
    if classify_final_writer_evidence() != "EVIDENCE_BOUND":
        failures.append("POSTGRES_EVIDENCE_REQUIRED")
    if classify_release_consume_evidence() != "EVIDENCE_BOUND":
        failures.append("OPERATIONAL_RELEASE_REPLAY_UNCERTIFIED")
    if classify_runtime_evidence() != "EVIDENCE_BOUND":
        failures.append("RUNTIME_ROLE_UNCERTIFIED")
    if PRODUCTION_PUBLIC_MODULUS is None:
        failures.append("CAMPAIGN_ANCHOR_ABSENT")
    publication, session = inspect_installed_publication()
    if publication != "PUBLICATION_VERIFIED":
        failures.append(publication)
    try:
        policy = load_standing_authorization(now=current)
        standing = "STANDING_AUTHORIZATION_EFFECTIVE"
    except GrantError as error:
        policy = {}
        standing = error.reason
        failures.append(error.reason)
    continuation = require_continuation_before_expiry(now=current)
    if continuation != "CAMPAIGN_CURRENT":
        failures.append(continuation)
    if probes is None:
        if not custody_available(APP_RUNTIME_PASSWORD_TARGET):
            failures.append("POSTGRESQL_APP_PASSWORD_UNAVAILABLE")
        try:
            from swingtrade.alpaca_paper_runtime_custody import read_delegated_signer_pem

            pem = read_delegated_signer_pem()
            if b"PRIVATE KEY" not in pem:
                failures.append("DELEGATED_SIGNER_UNAVAILABLE")
            pem = b""
        except GrantError:
            failures.append("DELEGATED_SIGNER_UNAVAILABLE")
    else:
        for name in (
            "signing",
            "delegated_signer",
            "database",
            "application_role",
            "broker",
            "paper_account",
            "campaign",
            "revocation",
            "source_ingestion",
            "runtime_service",
        ):
            probe = probes.get(name)
            if probe is None:
                failures.append(name.upper() + "_UNVALIDATED")
                continue
            result = probe()
            if result != "USABLE":
                failures.append(result)
    window = classify_market_window(current)
    if window == "HOLIDAY":
        failures.append("MARKET_HOLIDAY")
    elif not runtime_available(current) and window != "PREMARKET":
        if window == "RUNTIME_CLOSED":
            failures.append("RUNTIME_WINDOW_CLOSED")
    if policy and standing == "STANDING_AUTHORIZATION_EFFECTIVE":
        expires = str(policy.get("expires_at", ""))
        if expires == "":
            failures.append("STANDING_AUTHORIZATION_INCOMPLETE")
    recovery = recovery_decision([] if consume_classes is None else consume_classes)
    if recovery not in {"DURABLE_STATE_CLEAR", "HISTORICAL_TEST_A_QUARANTINED"}:
        failures.append(recovery)
    status = "READY" if failures == [] else "BLOCKED"
    return {
        "status": status,
        "failures": failures,
        "checkout": identity.get("status"),
        "commit": identity.get("commit"),
        "tree": identity.get("tree"),
        "writer_blob": installed_writer_blob(),
        "publication": publication,
        "session": session,
        "standing": standing,
        "market_window": window,
        "submit_calls": 0,
        "live": "DENIED",
        "prompts": 0,
    }


def main() -> None:
    """Print one concise readiness report. Never submit."""

    report = evaluate_premarket_readiness()
    print("PREMARKET_READINESS=" + str(report["status"]))
    print("SUBMIT_CALLS=0")
    print("LIVE=DENIED")
    failures = report["failures"]
    if isinstance(failures, list) and failures:
        print("READINESS_EXCEPTION=" + ",".join(str(reason) for reason in failures))
    if report["status"] != "READY":
        raise SystemExit(1)


if __name__ == "__main__":
    main()

"""Premarket readiness. This module never submits an order."""

from __future__ import annotations

from swingtrade.alpaca_paper_campaign import inspect_installed_publication
from swingtrade.alpaca_paper_evidence import (
    classify_final_writer_evidence,
    classify_release_consume_evidence,
    classify_runtime_evidence,
)
from swingtrade.alpaca_paper_grant import PRODUCTION_PUBLIC_MODULUS, GrantError
from swingtrade.alpaca_paper_lifecycle import installed_writer_blob, require_accepted_writer
from swingtrade.alpaca_paper_m13_acceptance import checkout_identity
from swingtrade.alpaca_paper_runtime_custody import (
    APP_RUNTIME_PASSWORD_TARGET,
    custody_available,
)
from swingtrade.alpaca_paper_standing_authorization import load_standing_authorization


def evaluate_premarket_readiness() -> dict[str, object]:
    """Return one readiness classification. Failure reasons stay actionable."""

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
        load_standing_authorization()
        standing = "STANDING_AUTHORIZATION_EFFECTIVE"
    except GrantError as error:
        standing = error.reason
        failures.append(error.reason)
    if not custody_available(APP_RUNTIME_PASSWORD_TARGET):
        failures.append("APPLICATION_RUNTIME_CREDENTIAL_UNAVAILABLE")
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
        "submit_calls": 0,
        "live": "DENIED",
    }


def main() -> None:
    """Print one concise readiness report. Never submit."""

    report = evaluate_premarket_readiness()
    print("PREMARKET_READINESS=" + str(report["status"]))
    print("SUBMIT_CALLS=0")
    print("LIVE=DENIED")
    failures = report["failures"]
    if isinstance(failures, list):
        for reason in failures:
            print("READINESS_FAILURE=" + str(reason))
    if report["status"] != "READY":
        raise SystemExit(1)


if __name__ == "__main__":
    main()

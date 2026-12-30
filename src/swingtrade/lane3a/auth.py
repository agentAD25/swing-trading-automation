"""Reply-source attestation. The From header alone is never trusted."""

from __future__ import annotations

from dataclasses import dataclass
from email import policy
from email.parser import BytesParser
from email.utils import parseaddr

from swingtrade.group4_email.source_authentication import assess_source_authentication
from swingtrade.lane3a.errors import TradeCompletionRejected

OFFLINE_SYNTHETIC_INTAKE = "OFFLINE_SYNTHETIC_INTAKE"


@dataclass(frozen=True)
class ReplyIntakeAttestation:
    """Intake result. MIME authentication headers remain claims, not proof."""

    authenticated_sender: str
    receiver_auth_ok: bool
    from_header: str
    mime_assessment: str
    trusted_receiver: bool
    trust_limitation: str
    intake_attestation: str


def attest_reply_source(
    *,
    from_header: str,
    authenticated_sender: str,
    receiver_auth_ok: bool,
    authorized_senders: frozenset[str],
    mime_raw: bytes | None = None,
    intake_attestation: str = "",
) -> ReplyIntakeAttestation:
    """Derive reply identity from intake attestation. Display names are ignored."""

    display_ignored = parseaddr(from_header)[1].strip().lower()
    del display_ignored
    mime_assessment = "NOT_ASSESSED"
    trusted_receiver = False
    trust_limitation = "FROM_HEADER_IS_NOT_OPERATOR_PROOF"
    if mime_raw is not None:
        assessment = assess_source_authentication(mime_raw)
        mime_assessment = assessment.assessment
        trusted_receiver = assessment.trusted_receiver
        trust_limitation = assessment.trust_limitation
        parsed_from = BytesParser(policy=policy.default).parsebytes(mime_raw).get("From", "")
        mime_sender = parseaddr(str(parsed_from))[1].strip().lower()
        if authenticated_sender.strip() == "":
            raise TradeCompletionRejected("SENDER_UNAUTHENTICATED")
        if mime_sender and mime_sender != authenticated_sender.strip().lower():
            raise TradeCompletionRejected("SENDER_SPOOFED")
        if trusted_receiver:
            raise TradeCompletionRejected("TRUSTED_RECEIVER_CLAIM_REJECTED")
    if intake_attestation not in {"", OFFLINE_SYNTHETIC_INTAKE}:
        raise TradeCompletionRejected("INTAKE_ATTESTATION_REJECTED")
    if not receiver_auth_ok:
        raise TradeCompletionRejected("SENDER_UNAUTHENTICATED")
    if mime_raw is not None and intake_attestation != OFFLINE_SYNTHETIC_INTAKE:
        raise TradeCompletionRejected("TRUSTED_RECEIVER_UNAVAILABLE")
    sender = authenticated_sender.strip().lower()
    if sender == "":
        raise TradeCompletionRejected("SENDER_UNAUTHENTICATED")
    if sender not in {item.lower() for item in authorized_senders}:
        raise TradeCompletionRejected("SENDER_SPOOFED")
    return ReplyIntakeAttestation(
        authenticated_sender=sender,
        receiver_auth_ok=True,
        from_header=from_header,
        mime_assessment=mime_assessment,
        trusted_receiver=False,
        trust_limitation=trust_limitation,
        intake_attestation=intake_attestation or "CALLER_INTAKE_ATTESTATION",
    )

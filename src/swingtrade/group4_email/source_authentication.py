"""Assess Authentication-Results without treating a From display name as proof."""

from __future__ import annotations

import re
from dataclasses import dataclass
from email import policy
from email.parser import BytesParser

from swingtrade.group4_email.signal_taxonomy import SourceAuth

_RESULT = re.compile(
    r"(?i)\b(dkim|spf|dmarc)\s*=\s*(pass|fail|neutral|none|temperror|permerror|softfail)\b"
)


@dataclass(frozen=True)
class SourceAssessment:
    dkim: str
    spf: str
    dmarc: str
    assessment: str
    from_display_trusted: bool


def assess_source_authentication(raw: bytes) -> SourceAssessment:
    """Read provider authentication headers. A From display name is never conclusive."""

    if type(raw) is not bytes or not raw:
        return _absent()
    message = BytesParser(policy=policy.default).parsebytes(raw)
    combined: list[str] = []
    for name in ("Authentication-Results", "ARC-Authentication-Results"):
        values = message.get_all(name, [])
        if values is None:
            continue
        for value in values:
            if isinstance(value, str):
                combined.append(value)
    if not combined:
        return _absent()
    found = {"dkim": "none", "spf": "none", "dmarc": "none"}
    for block in combined:
        for match in _RESULT.finditer(block):
            found[match.group(1).lower()] = match.group(2).lower()
    dkim = found["dkim"]
    spf = found["spf"]
    dmarc = found["dmarc"]
    if dkim == "fail" or dmarc == "fail" or spf in {"fail", "softfail"}:
        assessment = SourceAuth.AUTH_FAIL.value
    elif dkim == "pass" and dmarc == "pass":
        assessment = SourceAuth.AUTHENTICATED_ALIGNMENT.value
    elif dkim == "pass" or spf == "pass" or dmarc == "pass":
        assessment = SourceAuth.AUTH_PARTIAL.value
    else:
        assessment = SourceAuth.AUTH_HEADERS_ABSENT.value
    return SourceAssessment(
        dkim=dkim,
        spf=spf,
        dmarc=dmarc,
        assessment=assessment,
        from_display_trusted=False,
    )


def _absent() -> SourceAssessment:
    return SourceAssessment(
        dkim="none",
        spf="none",
        dmarc="none",
        assessment=SourceAuth.AUTH_HEADERS_ABSENT.value,
        from_display_trusted=False,
    )

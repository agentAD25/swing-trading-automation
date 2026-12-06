"""Assess receiving-server authentication results. Message-supplied headers are not proof."""

from __future__ import annotations

import re
from dataclasses import dataclass
from email import policy
from email.parser import BytesParser
from email.utils import parseaddr

from swingtrade.group4_email.signal_taxonomy import SourceAuth

_RESULT = re.compile(
    r"(?i)\b(dkim|spf|dmarc)\s*=\s*(pass|fail|neutral|none|temperror|permerror|softfail)\b"
)
_DKIM_DOMAIN = re.compile(r"(?i)\bheader\.(?:i|d)=@?([A-Za-z0-9.-]+)")
_DMARC_FROM = re.compile(r"(?i)\bheader\.from=@?([A-Za-z0-9.-]+)")
_AUTHSERV = re.compile(
    r"^\s*([A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?(?:\.[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?){1,8})\b"
)
_ARC_PREFIX = re.compile(r"^\s*i=\d+\s*;\s*", re.IGNORECASE)
_TRUSTED_AUTHSERV = frozenset({"mx.google.com"})


@dataclass(frozen=True)
class SourceAssessment:
    dkim: str
    spf: str
    dmarc: str
    assessment: str
    from_display_trusted: bool
    authserv_id: str
    aligned: bool
    trusted_receiver: bool = False
    header_reported: bool = False
    trust_limitation: str = "TRUSTED_RECEIVER_UNAVAILABLE"


def assess_source_authentication(raw: bytes) -> SourceAssessment:
    """Parse authentication headers as claims. MIME bytes cannot prove a receiving server."""

    if type(raw) is not bytes or not raw:
        return _unknown()
    message = BytesParser(policy=policy.default).parsebytes(raw)
    trusted_blocks: list[str] = []
    untrusted = False
    for name in ("Authentication-Results", "ARC-Authentication-Results"):
        values = message.get_all(name, [])
        if values is None:
            continue
        for value in values:
            if not isinstance(value, str):
                continue
            authserv = _authserv_id(value)
            if authserv in _TRUSTED_AUTHSERV:
                trusted_blocks.append(value)
            elif authserv:
                untrusted = True
    # A claimed authserv-id equal to mx.google.com is still only header text.
    from_domain = _from_domain(message.get("From"))
    if not trusted_blocks:
        assessment = (
            SourceAuth.AUTH_UNTRUSTED_HEADERS.value
            if untrusted
            else SourceAuth.AUTH_UNKNOWN.value
        )
        return SourceAssessment(
            dkim="none",
            spf="none",
            dmarc="none",
            assessment=assessment,
            from_display_trusted=False,
            authserv_id="",
            aligned=False,
            trusted_receiver=False,
            header_reported=untrusted,
            trust_limitation="TRUSTED_RECEIVER_UNAVAILABLE",
        )
    found = {"dkim": "none", "spf": "none", "dmarc": "none"}
    dkim_domains: list[str] = []
    dmarc_domains: list[str] = []
    for block in trusted_blocks:
        for match in _RESULT.finditer(block):
            method = match.group(1).lower()
            result = match.group(2).lower()
            previous = found[method]
            conflict = {previous, result} & {"pass", "fail", "softfail"}
            if previous not in {"none", result} and conflict:
                return SourceAssessment(
                    dkim=found["dkim"],
                    spf=found["spf"],
                    dmarc=found["dmarc"],
                    assessment=SourceAuth.AUTH_CONFLICT.value,
                    from_display_trusted=False,
                    authserv_id="mx.google.com",
                    aligned=False,
                    trusted_receiver=False,
                    header_reported=True,
                    trust_limitation="MIME_AUTHSERV_ID_IS_NOT_RECEIVING_PROOF",
                )
            found[method] = result
        dkim_domains.extend(_DKIM_DOMAIN.findall(block))
        dmarc_domains.extend(_DMARC_FROM.findall(block))
    dkim = found["dkim"]
    spf = found["spf"]
    dmarc = found["dmarc"]
    aligned = _aligned(from_domain, dkim_domains, dmarc_domains)
    if dkim == "fail" or dmarc == "fail" or spf in {"fail", "softfail"}:
        assessment = SourceAuth.AUTH_FAIL.value
    elif dkim == "pass" and dmarc == "pass" and aligned:
        assessment = SourceAuth.HEADER_REPORTED_ALIGNMENT.value
    elif dkim == "pass" or spf == "pass" or dmarc == "pass":
        assessment = SourceAuth.AUTH_PARTIAL.value
    else:
        assessment = SourceAuth.AUTH_UNKNOWN.value
    return SourceAssessment(
        dkim=dkim,
        spf=spf,
        dmarc=dmarc,
        assessment=assessment,
        from_display_trusted=False,
        authserv_id="mx.google.com",
        aligned=aligned,
        trusted_receiver=False,
        header_reported=True,
        trust_limitation="MIME_AUTHSERV_ID_IS_NOT_RECEIVING_PROOF",
    )


def _authserv_id(block: str) -> str:
    trimmed = _ARC_PREFIX.sub("", block, count=1)
    match = _AUTHSERV.match(trimmed)
    if match is None:
        return ""
    return match.group(1).lower()


def _from_domain(value: object) -> str:
    if not isinstance(value, str) or value.strip() == "":
        return ""
    _display, address = parseaddr(value)
    if "@" not in address:
        return ""
    domain = address.rsplit("@", 1)[1].strip().lower().strip("<>")
    if domain == "" or "." not in domain:
        return ""
    return domain


def _aligned(from_domain: str, dkim_domains: list[str], dmarc_domains: list[str]) -> bool:
    if from_domain == "":
        return False
    candidates = [item.lower().lstrip("@") for item in (*dkim_domains, *dmarc_domains) if item]
    if not candidates:
        return False
    for domain in candidates:
        if from_domain == domain or from_domain.endswith("." + domain):
            return True
    return False


def _unknown() -> SourceAssessment:
    return SourceAssessment(
        dkim="none",
        spf="none",
        dmarc="none",
        assessment=SourceAuth.AUTH_UNKNOWN.value,
        from_display_trusted=False,
        authserv_id="",
        aligned=False,
        trusted_receiver=False,
        header_reported=False,
        trust_limitation="TRUSTED_RECEIVER_UNAVAILABLE",
    )

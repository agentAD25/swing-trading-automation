"""Canonical Lane 2 credential names. This module stores no secret values."""

from __future__ import annotations

INVENTORY = (
    {
        "name": "Alpaca PAPER Signing Key Passphrase",
        "purpose": "Unlock the encrypted Alpaca PAPER private signing key",
        "custody": (
            "Operator memory; future target "
            "swing-trading/lane2/alpaca/paper/signing-passphrase"
        ),
        "owner": "Operator",
        "runtime_access": (
            "Attended unlock today; unattended runtime must not receive "
            "the root passphrase"
        ),
        "historical_aliases": ("Campaign signing passphrase",),
    },
    {
        "name": "Alpaca PAPER Private Signing Key",
        "purpose": "Root campaign and operational-release signatures",
        "custody": "%LOCALAPPDATA%\\swing-trading\\lane2\\alpaca-campaign-signing\\private-key.pem",
        "owner": "Operator",
        "runtime_access": (
            "Operator-controlled root key; runtime receives only a "
            "bounded delegated signer"
        ),
        "historical_aliases": ("private-key.pem", "campaign signing key"),
    },
    {
        "name": "Alpaca PAPER API Key ID",
        "purpose": "Alpaca PAPER API authentication",
        "custody": "Windows Credential Manager swing-trading/lane2/alpaca/paper/key-id",
        "owner": "Operator",
        "runtime_access": "Runtime CredRead of the ADR-0008 PAPER target only",
        "historical_aliases": ("PAPER_KEY_ID_TARGET",),
    },
    {
        "name": "Alpaca PAPER API Secret",
        "purpose": "Alpaca PAPER API authentication",
        "custody": "Windows Credential Manager swing-trading/lane2/alpaca/paper/secret",
        "owner": "Operator",
        "runtime_access": "Runtime CredRead of the ADR-0008 PAPER target only",
        "historical_aliases": ("PAPER_SECRET_TARGET",),
    },
    {
        "name": "PostgreSQL Cluster Administrator Password",
        "purpose": "Cluster administration",
        "custody": "Operator attended custody",
        "owner": "Operator",
        "runtime_access": "Denied to the application runtime",
        "historical_aliases": ("postgres password", "cluster administrator"),
    },
    {
        "name": "PostgreSQL Migrator Password",
        "purpose": "Schema migration",
        "custody": "Operator attended custody",
        "owner": "Operator",
        "runtime_access": "Denied to the application runtime",
        "historical_aliases": ("migrator password",),
    },
    {
        "name": "PostgreSQL Application Runtime Password",
        "purpose": "swingtrade_app runtime authentication",
        "custody": (
            "Operator attended prompt today; future target "
            "swing-trading/lane2/postgres/app-runtime"
        ),
        "owner": "Operator",
        "runtime_access": "Application role only; never migrator or administrator",
        "historical_aliases": ("Application-role password", "swingtrade_app password"),
    },
    {
        "name": "Gmail OAuth Credentials",
        "purpose": "Lane 3 Gmail read access",
        "custody": "Lane 3 Windows custody",
        "owner": "Lane 3 / Operator",
        "runtime_access": "Lane 2 does not read Gmail credentials",
        "historical_aliases": ("Gmail grant key",),
    },
    {
        "name": "Lane 3 Handoff Authentication Key",
        "purpose": "Authenticate StatsEdge handoff publication",
        "custody": "Lane 3 custody",
        "owner": "Lane 3 / Operator",
        "runtime_access": "Lane 2 consumes a published handoff and does not read this key",
        "historical_aliases": ("grant-key",),
    },
)


def canonical_names() -> tuple[str, ...]:
    """Return the canonical credential names."""

    return tuple(str(item["name"]) for item in INVENTORY)

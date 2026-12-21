"""Canonical Lane 2 credential names. This module stores no secret values."""

from __future__ import annotations

INVENTORY = (
    {
        "name": "RSA Signing Key Password",
        "purpose": "Unlock the encrypted RSA private signing key",
        "custody": (
            "Operator memory; enrollment target "
            "swing-trading/lane2/alpaca/paper/signing-passphrase"
        ),
        "owner": "Operator",
        "runtime_access": (
            "Root password stays operator-controlled; unattended runtime "
            "must not receive unrestricted root signing authority"
        ),
        "historical_aliases": (
            "Campaign signing passphrase",
            "Signing-key passphrase",
            "Private-key passphrase",
            "Alpaca PAPER Signing Key Passphrase",
        ),
        "account": "",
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
        "account": "",
    },
    {
        "name": "Alpaca PAPER API Key ID",
        "purpose": "Alpaca PAPER API authentication",
        "custody": "Windows Credential Manager swing-trading/lane2/alpaca/paper/key-id",
        "owner": "Operator",
        "runtime_access": "Runtime CredRead of the ADR-0008 PAPER target only",
        "historical_aliases": ("PAPER_KEY_ID_TARGET",),
        "account": "",
    },
    {
        "name": "Alpaca PAPER API Secret",
        "purpose": "Alpaca PAPER API authentication",
        "custody": "Windows Credential Manager swing-trading/lane2/alpaca/paper/secret",
        "owner": "Operator",
        "runtime_access": "Runtime CredRead of the ADR-0008 PAPER target only",
        "historical_aliases": ("PAPER_SECRET_TARGET",),
        "account": "",
    },
    {
        "name": "PostgreSQL Cluster Admin Password",
        "purpose": "Cluster administration",
        "custody": "Operator attended custody",
        "owner": "Operator",
        "runtime_access": "Denied to the application runtime",
        "historical_aliases": (
            "Cluster admin password",
            "PostgreSQL superuser password",
            "swingtrade_cluster_admin password",
            "PostgreSQL Cluster Administrator Password",
        ),
        "account": "swingtrade_cluster_admin",
    },
    {
        "name": "PostgreSQL Migrator Password",
        "purpose": "Schema migration",
        "custody": "Operator attended custody",
        "owner": "Operator",
        "runtime_access": "Denied to the application runtime",
        "historical_aliases": ("Migration password", "Migrator password"),
        "account": "swingtrade_migrator",
    },
    {
        "name": "PostgreSQL App Password",
        "purpose": "swingtrade_app runtime authentication",
        "custody": (
            "One-time enrollment target swing-trading/lane2/postgres/app-runtime "
            "or current-user DPAPI"
        ),
        "owner": "Operator",
        "runtime_access": "Application role only; never migrator or administrator",
        "historical_aliases": (
            "Application-role password",
            "Application runtime password",
            "Runtime password",
            "PostgreSQL Application Runtime Password",
        ),
        "account": "swingtrade_app",
    },
    {
        "name": "Windows Admin Password",
        "purpose": "Windows authentication or administrative elevation",
        "custody": "Operator Windows account",
        "owner": "Operator",
        "runtime_access": "Denied to the application runtime",
        "historical_aliases": (
            "PowerShell admin password",
            "Lane 2 Win Admin",
            "Windows administrator password",
        ),
        "account": "",
    },
    {
        "name": "Gmail OAuth Credentials",
        "purpose": "Lane 3 Gmail read access",
        "custody": "Lane 3 Windows custody",
        "owner": "Lane 3 / Operator",
        "runtime_access": "Lane 2 does not read Gmail credentials",
        "historical_aliases": ("Gmail grant key",),
        "account": "",
    },
    {
        "name": "Lane 3 Handoff Authentication Key",
        "purpose": "Authenticate StatsEdge handoff publication",
        "custody": "Lane 3 custody",
        "owner": "Lane 3 / Operator",
        "runtime_access": "Lane 2 consumes a published handoff and does not read this key",
        "historical_aliases": ("grant-key",),
        "account": "",
    },
)

CANONICAL_OPERATOR_NAMES = (
    "RSA Signing Key Password",
    "PostgreSQL Cluster Admin Password",
    "PostgreSQL Migrator Password",
    "PostgreSQL App Password",
    "Windows Admin Password",
    "Alpaca PAPER API Key ID",
    "Alpaca PAPER API Secret",
)

FORBIDDEN_OPERATOR_PROMPTS = (
    "Campaign signing passphrase",
    "Alpaca PAPER Signing Key Passphrase",
    "PostgreSQL Application Runtime Password",
    "Application-role password",
)


def canonical_names() -> tuple[str, ...]:
    """Return the canonical credential names."""

    return tuple(str(item["name"]) for item in INVENTORY)


def operator_prompt(name: str) -> str:
    """Return the exact operator-facing prompt for one canonical credential."""

    if name not in canonical_names():
        raise ValueError("CREDENTIAL_NAME_UNKNOWN")
    return name + ": "

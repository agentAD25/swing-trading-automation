# ADR-0019: Lane 3A offline Windows credential custody

- Status: Accepted
- Date: 2026-12-24
- Sole Phase 1 decider: Human Operator
- Scope: Offline Lane 3A Gmail refresh-token custody, Desktop OAuth shapes, and commissioning activation
- Supersedes: None
- Superseded by: None

## Context

Lane 3A needs a refresh token that can send approval mail and read Operator
replies. The production StatsEdge token remains bound to
`https://www.googleapis.com/auth/gmail.readonly` and
`swing-trading/lane3/gmail/dev/refresh-token`. Google Desktop OAuth
documentation states that incremental authorization is not supported for
installed apps. An existing readonly refresh token therefore does not gain
`gmail.send` automatically.

Accepted ADR-0006 covers only the Lane 3 production target and an offline
mocked adapter. It does not name
`swing-trading/lane3a/gmail/dev/refresh-token`. Canonical current state still
denies real credential reads, writes, OAuth consent, and Gmail network calls.

This proposal records a separate Lane 3A custody target and an offline
implementation that reuses the accepted Credential Manager constants without
expanding the production allowlist.

## Safety impact

`DRY_RUN` remains the only authorized execution mode. This proposal does not
authorize a real credential enrollment, OAuth consent, token exchange, Gmail
API request, mailbox access, broker activity, `SIM`, `LIVE`, or production
integration. The production StatsEdge target must never be read, overwritten,
replaced, deleted, migrated, or revoked by this feature.

Unit tests use synthetic secrets and an injected OS boundary. Real
`CredWriteW`, `CredReadW`, `CredDeleteW`, and `CredFree` stay fail-closed until
a later operational authorization is effective. `TRADE_COMPLETION_EMAIL_WORKFLOW_ENABLED`
remains `False`. A grant file, environment variable, caller flag, or fixture
object alone cannot activate Gmail network operations.

## Options considered

### Option A — Separate Lane 3A target and fail-closed native adapter

Keep the production target isolated. Store one Lane 3A refresh token at
`swing-trading/lane3a/gmail/dev/refresh-token` using `CRED_TYPE_GENERIC` and
`CRED_PERSIST_LOCAL_MACHINE` for the current Windows user. Initial store fails
on collision. Replacement requires a separately accepted renewal contract.
Lane 3A Desktop OAuth requests `gmail.readonly` and `gmail.send` together with
PKCE S256. Commissioning activation requires exact source identity, file-loaded
grants, custody presence, granted scopes, mailbox hash, PAPER-only context, and
zero brokerage authorization.

### Option B — Reuse the production StatsEdge token

Rejected. Incremental Desktop authorization is unsupported, and the production
token must not be expanded or overwritten.

## Decision

Option A is accepted.

The Operator issued
`OPERATOR_ADR0019_LANE3A_OFFLINE_WINDOWS_CREDENTIAL_CUSTODY_OPTION_A_ACCEPTED`
for independently verified PR #185 descendant
`92613935bbe6a91db4432a05ee146a552116c0ae`, tree
`6291188530ce75543a3fcf8c3c5c963ffe8ce26d`, verifier
`cef8a65b-9dcb-43da-8611-fc4432235377`. This record is a separate
attestation descendant and does not rewrite that certified tree.

Accepted Option A is the Lane 3A custody design: dedicated target
`swing-trading/lane3a/gmail/dev/refresh-token`, `CRED_TYPE_GENERIC`,
`CRED_PERSIST_LOCAL_MACHINE` for the current Windows user, collision
refusal, separate renewal authority, Desktop OAuth PKCE S256, scopes
`gmail.readonly` and `gmail.send`, production StatsEdge isolation,
source-bound commissioning, PAPER-only, zero brokerage, `LIVE` denied.

This Decision is design/policy acceptance only. It does not enroll a
credential, open Google consent, send mail, or authorize Alpaca.

## Consequences

Lane 3A has a named custody target distinct from StatsEdge. Acceptance
does not authorize real credential access or Gmail network use.

## Validation and rollback

Offline tests cover installation, collision, production isolation, scope
failure, mailbox mismatch, activation denial, and secret redaction. Rollback
leaves the production StatsEdge credential and poller unchanged.

## Unresolved questions

- Operator confirmation of the sending mailbox.
- Later operational authorization for real Credential Manager enrollment and
  Desktop OAuth consent.
- Lane 1 integration of any independently certified Lane 3A candidate.

## Evidence

- Google, "OAuth 2.0 for Desktop Apps",
  https://developers.google.com/identity/protocols/oauth2/native-app, accessed
  2026-12-24. Supports: incremental authorization is not supported for
  installed apps or devices; Desktop clients must use PKCE.
- Accepted ADR-0006, repository record
  `docs/adr/0006-lane3-offline-windows-credential-adapter.md`. Supports:
  production target, generic type, local-machine persistence, collision-on-
  existing, and `CredFree` after native read. Limitation: ADR-0006 does not
  name the Lane 3A target and does not authorize native calls.

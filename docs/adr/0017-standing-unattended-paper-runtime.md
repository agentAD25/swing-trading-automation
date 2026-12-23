# ADR-0017: Standing unattended Alpaca PAPER runtime

- Status: Proposed
- Date: 2026-12-21
- Sole Phase 1 decider: Human Operator
- Scope: Bounded unattended PAPER execution after standing policy authorization
- Supersedes: None
- Superseded by: None

## Context

The accepted ADR-0012 campaign is attended. Routine operational-release
signing currently prompts for the RSA Signing Key Password, and
the application runtime currently prompts for the PostgreSQL App Password. On 2026-12-21 the Test A packet prepared a valid unsigned
release and then stopped at `PASSPHRASE_REJECTED` with `SUBMIT_CALLS=0`.
A later recovery packet stopped because durable inspection counted every
`paper_release_consume` row, including historical acceptance-test records.

The operator has identified repeated interactive passphrases, database
password prompts, authorization phrases, market-open intervention, and
incorrect historical-state classification as incompatible with an automated
trading service. General development approval is not economic authority.

## Safety impact

`DRY_RUN` remains the offline default. `LIVE` remains denied. This proposal
does not activate unattended execution, read credentials, or submit orders.
A denied capability stays unauthorized until independent verification,
canonical integration, signed standing authorization, and operational
custody are all effective.

## Options considered

### Option A

Keep the operator root signing key offline. Install a signed standing policy
that binds PAPER host, account, instruments, sources, directions, quantity,
notional, exposure, daily and campaign limits, order type, time-in-force,
market-calendar windows, freshness, expiration, revocation, and emergency
disable. Give the runtime a bounded delegated signer and Windows custody for
the PostgreSQL App Password. Renew short-lived runtime
sessions under that standing policy. Classify durable recovery by exact
operational identity. Fail closed when custody, policy, calendar, or
evidence is missing.

### Option B

Continue attended per-order passphrases and confirmation phrases. This
preserves the current ceremony and leaves the production automation defect
unresolved.

## Decision

## Consequences

Until this ADR is accepted and the named gates pass, unattended submission
stays closed. Campaign identity, counters, consumed releases, and historical
receipts are preserved. Trust-root rotation is a separate Operator procedure.

## Validation and rollback

Option A, if later accepted, is source-exact. An
`unattended-activation.json` record is effective only when trusted
`checkout_identity()` matches that record's `source_commit` and
`source_tree`, the campaign remains `paper-campaign-1`, and `live` remains
`DENIED`. A record bound to installed source `57ab12f8985c597495299def119fbb929d4784f3`
cannot authorize a different executable. Environment values are not trusted
source identity. Scheduled cycles emit one terminal
`UNATTENDED_CYCLE_OUTCOME`; activation is not order consumption.

This section does not accept the ADR and does not activate unattended
submission.

## Unresolved questions

- Operator acceptance of Option A for a named successor commit and tree.
- Source-exact reactivation after any future deployment.
- Instruction-specific grants remain separate from standing policy.

# Lane 2A approved-trade consumer contract

Status: branch-local implementation contract. Not an accepted ADR.
Schema: `lane2a.approved_trade.1`. Compatible with Lane 3A `lane3a.completion.1`.

## Digests

Lane 3A/Lane 4A upstream economics digest remains:

`symbol|side|entry_limit|stop_loss|targets|quantity|valid_until|order_type|time_in_force|decision`

Lane 2A does not redefine that digest. Downstream envelope digest
`lane2a.envelope.1` binds every execution-relevant economic and authority
field, including stop trigger, time rules, target trigger, entry expiration,
maximum notional, account, campaign, approval identities, and the upstream
digest.

## Admission

Lane 2A consumes a previously admitted, independently authenticated durable
handoff. Caller Boolean flags are claims only. Lifecycle consumption requires
a trusted approval receipt, matching envelope digest, campaign/account
binding, admission identity, and outbox identity. Fixture seeding is testing
only and is not lifecycle admission authority.

A Gmail callback or mutable email body is not authorization.

Unmerged PR #185 is inspected read-only and is not imported into this runtime.

## Recovery versus new entry

New economic exposure requires unexpired approval and entry eligibility.
Observation and reconciliation of an already submitted order do not create a
second submission. Expiration does not erase an existing `client_order_id`.

## Current economic grant

Operational grants are evaluated through
`economic_admission_effective()`. Canonical main still authorizes PAPER AAPL
BUY 1 LIMIT DAY, max notional 500. Public economic-admission JSON
`expires_at=1799080931`. SELL entry, stops, targets, brackets, multi-target
exits, timed liquidation, new instruments, and LIVE remain unauthorized.
Engineering support is not a grant.

A protected Lane 3A instruction is refused with
`PROTECTIVE_EXIT_UNAUTHORIZED` rather than submitted as an unprotected entry.

## Protection model

Alpaca equity supports native `bracket` / `oco` / `oto` for one take-profit
and one stop. Bracket children activate only after a complete parent fill.
Held, rejected, or canceled children are not confirmed coverage. Multiple
targets are not a native Alpaca bracket.

Timed and protective exits require broker-shaped submission and fill
evidence. Direct synthetic position mutation is not execution proof.

## Durability

Lane 4A owns PostgreSQL schema. Offline lifecycle tests still use a
versioned synthetic durability port. The isolated
`Lane4ADurabilityAdapter` consumes certified
`lane4a.trade_completion.5` at
`d047a300a5b57b27b9e8938143351689a4d3ddb8` /
`06c5d3589273dd74dc02645e480759ad34552528`. Assignment-time v4
`lane4a.trade_completion.4` is historical. Combined tests load that
certified source beside Lane 2A and do not import it into the installed
runtime. Production entrypoint is not wired. Source compatibility is not
operational authorization. Genuine broker-native OCO evidence is not
originated here.

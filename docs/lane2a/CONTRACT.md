# Lane 2A approved-trade consumer contract

Status: branch-local implementation contract. Not an accepted ADR.
Schema: `lane2a.approved_trade.1`. Compatible with Lane 3A `lane3a.completion.1`.

## Admission

Lane 2A consumes only an authenticated, attended-confirmed, durably admitted
handoff. Required identities: source digest, approval revision, approval
receipt, campaign, durable admission, outbox delivery, and broker
idempotency. A Gmail callback or mutable email body is not authorization.

Unmerged PR #185 is inspected read-only and is not imported into this runtime.

## Current economic grant

Canonical main still authorizes PAPER AAPL BUY 1 LIMIT DAY, max notional 500.
Public economic-admission JSON `expires_at=1799080931`. SELL entry, stops,
targets, brackets, multi-target exits, timed liquidation, new instruments,
and LIVE remain unauthorized. Engineering support is not a grant.

A protected Lane 3A instruction is refused with
`PROTECTIVE_EXIT_UNAUTHORIZED` rather than submitted as an unprotected entry.

## Protection model

Alpaca equity supports native `bracket` / `oco` / `oto` for one take-profit
and one stop. Bracket children activate only after a complete parent fill.
Multiple targets are not a native Alpaca bracket. Lane 2A models sequential
OCO/target replacement offline and fails closed when whole-share allocation
is impossible.

## Durability

Lane 4A owns PostgreSQL schema. This branch uses a versioned synthetic
durability port and records the required fields in `LANE4A_HANDOFF.md`.

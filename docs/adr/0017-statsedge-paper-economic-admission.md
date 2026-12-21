# ADR-0017: StatsEdge PAPER economic admission

- Status: Accepted
- Date: 2026-12-21
- Sole Phase 1 decider: Human Operator
- Scope: Fail-closed Lane 3 source admission of authentic StatsEdge
  instructions into a bounded Alpaca PAPER economic path, plus
  authenticated cross-process handoff publication
- Supersedes: None
- Superseded by: None

## Context

Accepted ADR-0016 Option A is the inspection-label rule. It does not
authorize economic dispatch, a StatsEdge `OrderIntent`, or broker
submission. `economic_admission_accepted()` remains false until a later
named Operator decision is effective for exact source.

Lane 2 PR #169 consumes `FORWARD_TEST_B_HANDOFF` through
`LANE2_STATSEDGE_HANDOFF_PATH` and requires quantity, order type, and
time-in-force other than `NONE`, plus `economic_admission=True` and
`broker_submission=True`. Inspection packets currently emit those
economic fields as `NONE`.

Lane 2 proposed `OPERATOR_LANE2_STATSEDGE_PAPER_ECONOMIC_ADMISSION_AUTHORIZED`.
Lane 3 owns mailbox-derived source admission. A Lane 2 identifier is
not authority over Lane 3 ingestion.

No authentic current complete StatsEdge instruction is observed at the
time of this proposal. Quantity, order type, and TIF are not inferred
from newsletter prose.

## Safety impact

`LIVE` stays unauthorized. Alpaca requests, credentials, PostgreSQL
writes, and Gmail mutations are not introduced. The default public
record is inert. A true admission result is not an order. Operator-
supplied execution fields must not be labeled as StatsEdge content.
Publication uses a dedicated HMAC key and never reads `grant-key.bin`.

## Options considered

### Option A — Fail-closed Lane 3 public grant plus authenticated handoff

Add `statsedge_economic_admission.py` that evaluates a canonical public
JSON record with exact decision, scope, PAPER host, BUY, one share,
LIMIT, DAY, $500 max notional, expiration, revocation, and exact-source
binding. Instruction-specific grants bind authentic identity, digest,
fingerprint, timestamps, and operator-supplied execution fields.
Authenticated publication seals `FORWARD_TEST_B_HANDOFF` packets without
changing the Lane 2 consumer schema.

Benefits: Lane 3 ownership is explicit; inspection-only ADR-0016 remains
in force until this ADR is Accepted and the grant is effective; Lane 2
PR #169 stays compatible.

Costs: a Dual S+A public-authorization amendment is required before
production admission can become true; changing `economic_admission_accepted()`
changes the eligibility source blob.

### Option B — Treat the Lane 2 decision identifier as Lane 3 authority

Rejected: it collapses source admission into broker-consumer naming and
violates workstream ownership.

## Decision

Option A is accepted.

The Operator issued
`OPERATOR_ADR0017_STATSEDGE_PAPER_ECONOMIC_ADMISSION_OPTION_A_ACCEPTED`
for certified executable source
`70e20d191d0f0abe9a5ad12562fafc2aaee2b63a`, tree
`ba43bac2403eae080eb2c6e720e96882b2f33e4c`, verifier
`b732869d-f252-42b2-9266-5c7954474135`.

The matching public-record decision is
`OPERATOR_LANE3_STATSEDGE_PAPER_ECONOMIC_ADMISSION_AUTHORIZED`. That
record is live-effective only when it is the `origin/main` document,
names this source, and `economic_admission_effective()` is true. A true
result is not an order, not an instruction grant, not LIVE, and not a
campaign extension. Lane 2
`docs/adr/0017-standing-unattended-paper-runtime.md` remains a distinct
Proposed identity and is not accepted by this Decision.

## Consequences

Instruction-specific grants cannot be fabricated before a real complete
instruction exists. Lane 2 still owns broker execution, signed campaign,
and operational release. Admission expires with the currently effective
signed PAPER campaign (`expires_at=1797888816`) and does not extend it.

## Validation and rollback

Offline tests must prove inert default, forged/revoked/LIVE/wrong-blob
failure, synthetic authorized publication, tamper rejection, duplicate
rejection, grant-key refusal, and PR #169 packet-key compatibility.
Rollback is leaving `economic_admission_accepted()` closed and not
deploying the Windows Gmail checkout.

## Unresolved questions

- Authentic current complete StatsEdge instruction identity for the
  instruction-specific grant.
- Whether a later successor campaign requires a new Dual S+A window
  after `1797888816`.
- Whether Lane 2 later verifies the HMAC envelope itself rather than
  the materialized plaintext packet.

## Evidence

- Repository: `src/swingtrade/group4_email/signal_eligibility.py`
  `economic_admission_accepted` and `render_forward_handoff`. Access
  date 2026-12-21. Claim: inspection packets emit `quantity=NONE` and
  admission is closed until a later grant.
- Lane 2 PR #169 `src/swingtrade/alpaca_paper_statsedge_consumer.py`
  commit `3a00562b648c785528d372623d403c7f4f3aff3d`. Access date
  2026-12-21. Claim: consumer requires authenticated complete packet
  fields and `economic_admission_accepted()`.
- Accepted ADR-0016 Option A on canonical `main`. Claim: inspection
  labels are not economic authority.

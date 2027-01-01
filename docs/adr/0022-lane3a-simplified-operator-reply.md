# ADR-0022: Lane 3A simplified Operator reply

- Status: Proposed
- Date: 2027-01-01
- Sole Phase 1 decider: Human Operator
- Scope: Future ordinary trade-completion Operator replies
- Supersedes: None
- Superseded by: None

## Context

The active commissioning contract requires a 15-field unquoted reply, including
`REQUEST_ID`, `SOURCE_CONTENT_DIGEST`, `NONCE`, and `APPROVAL_TOKEN`. The first
genuine commissioning reply left three of those fields as literal placeholders.
Those placeholders were not reached because intake returned `reply_count=0`
before parse.

Ordinary future completion requests should let the Operator supply missing
economic fields and an explicit decision. Transport correlation, source digest,
campaign binding, revision, expiration, authorized sender evidence, replay
prevention, and independent confirmation must remain mandatory.

## Safety impact

A simplified body cannot authorize a trade by subject, display name, receipt, or
thread membership alone. Placeholder values remain rejected. Commissioning
request `apr_0b21b78d6fa8d0b3f205fcc19573d985` stays on the 15-field contract.
This Proposed ADR cannot authorize Gmail, credentials, broker submission, or
LIVE.

## Options considered

### Option A

Keep the 15-field Operator body for every request.

### Option B

Accept an economic-only body only after intake has already bound the message to
the outstanding request through authenticated sender evidence and RFC
correlation, then reconstruct the stored request fields locally.

## Decision

Leave blank while status is `Proposed`.

## Consequences

If later accepted, future completion mail can present a shorter Operator
template. Commissioning and any unverified request format remain on the current
parser until a separate Operator decision.

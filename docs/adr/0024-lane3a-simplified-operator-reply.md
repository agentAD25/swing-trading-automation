# ADR-0024: Lane 3A simplified Operator reply

- Status: Proposed
- Date: 2027-01-01
- Sole Phase 1 decider: Human Operator
- Scope: Future ordinary trade-completion Operator replies
- Supersedes: None
- Superseded by: None

## Context

ADR-0022 is already reserved by Lane 4 for the Proposed new-exposure admission
ceiling. This Lane 3A proposal therefore uses ADR-0024 and does not overwrite
that Lane 4 document.

The active commissioning contract requires a 15-field unquoted reply, including
`REQUEST_ID`, `SOURCE_CONTENT_DIGEST`, `NONCE`, and `APPROVAL_TOKEN`. The first
genuine commissioning reply left three of those fields as literal placeholders.

Ordinary future completion requests should let the Operator supply missing
economic fields and an explicit decision. A REJECT must not require the
Operator to invent economic parameters for a real incomplete trade. Transport
correlation, source digest, campaign binding, revision, expiration, authorized
sender evidence, replay prevention, and independent confirmation remain
mandatory.

The 2027-01-02 field-boundary repair makes the 15-field parser accept
unambiguous `KEY=VALUE` fields even when Gmail or clipboard wrapping places
more than one field on a physical line. That repair does not activate this
Proposed ADR and does not change the active commissioning contract.

Genuine commissioning recovery of `1a2d3d1cf07d7331` later recorded a
REJECT-only 15-field acceptance. Offline engineering now includes a
simplified parser, a missing-economics template, and fail-closed binding
when stored request authority is absent. `SIMPLIFIED_OPERATOR_REPLY_CONTRACT_ENABLED`
remains False. Commissioning stays on the 15-field contract.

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
correlation, then reconstruct the stored request fields locally. A REJECT may
reuse stored economics when the Operator supplies only `DECISION=REJECT`.

## Decision

Leave blank while status is `Proposed`.

## Consequences

If later accepted, future completion mail can present a shorter Operator
template. Commissioning and any unverified request format remain on the current
parser until a separate Operator decision.

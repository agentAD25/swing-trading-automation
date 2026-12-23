# Lane 3A trade-completion contract

Status: branch-local implementation contract. Not an accepted ADR.

## Purpose

Convert an incomplete authentic StatsEdge idea into a fully specified,
operator-approved instruction candidate. Approval is not a broker grant.

## Classification

`TRADE_IDEA_NEEDS_COMPLETION` is non-executable. Existing
`COMPLETE_INSTRUCTION_CANDIDATE` / ADR-0016 eligibility is not weakened.
Missing fields remain missing. Source values keep `STATSEDGE_SOURCE`
provenance and are not overwritten by inferred values.

## Schema

Version `lane3a.completion.1`. Decimal-safe prices and quantities.
Timezone-aware instants. PAPER host only. `LIVE` refused.

## Approval

HMAC token binds request id, source identity, digest, revision, nonce,
expiry, and campaign. Request id alone is not authorization. A reply must
echo `SOURCE_CONTENT_DIGEST`. A shared nonce in email is not independent
Operator-identity proof. Economic handoff requires attended confirmation
bound to the approved economic fields. See `ASSURANCE_MODEL.md`.

## Feature gate

`TRADE_COMPLETION_EMAIL_WORKFLOW_ENABLED=False`. Import, merge, or deploy
does not enable the workflow.

## Non-effects

No Gmail send, no Gmail selector change, no PostgreSQL mutation, no Lane 2
broker change, no `LIVE` path.

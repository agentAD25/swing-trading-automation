# ADR-0019: Privacy-minimized StatsEdge arrival metadata

- Status: Proposed
- Date: 2026-12-24
- Sole Phase 1 decider: Human Operator
- Scope: Non-executable local arrival-time metadata for labeled StatsEdge
  Gmail acquisition, to support a later evidence-based polling-cadence review
- Supersedes: None
- Superseded by: None

## Context

The six-slot Gmail poller is Operator-authorized
(`OPERATOR_LANE3_GMAIL_FOUR_HOUR_READONLY_POLLING_AUTHORIZED`). A 2026-12-24
read-only review classified schedule reduction as
`LANE3_SCHEDULING_REDUCTION_PREMATURE_INSUFFICIENT_HISTORY` because genuine
acquired-message `internalDate` values are coarsened to `YYYY-MM-DD` in the
ADR-0014 research store and are not retained elsewhere. Task Scheduler does
not keep stdout. `IngestionLedger` is not wired to production.

This record proposes a **separate** local metadata store. It does not amend
ADR-0003, ADR-0013, or ADR-0014. It does not authorize a polling-cadence
change, extra Gmail GETs, historical mailbox reconstruction, Lane 3A reply
intake, or economic execution.

A 2026-12-24 operational safety review found that coupling optional metadata
writes to `_remember_completed` could independently abort authentic StatsEdge
inspection and authenticated publication. Accepted ADR-0014 already requires
fail-closed **research** persistence before checkpoint. That requirement does
not extend to optional scheduling telemetry. No accepted ADR conflict was
found with isolating metadata failures.

## Safety impact

Rows are non-executable scheduling-analysis artifacts.
`economic_dispatch=False` and `order_intent=NONE` are mandatory. Raw bodies,
subject lines, senders, mailbox identity, raw provider IDs, OAuth material,
HMAC keys, page tokens, prices, and broker-account data are forbidden. HMAC
identity uses the content digest as **input only**. Tamper, malformed schema,
ACL failure, and capacity exhaustion are detected and recorded as explicit
telemetry gaps. Corrupted metadata files are not automatically deleted.
Metadata-write failure must not prevent inspection, authenticated
publication, or required ADR-0014 research persistence, and must not by
itself prevent checkpoint acknowledgment of those mandatory artifacts. The
store must not create an executable trade, falsely acknowledge publication,
or change an economic decision. The certified Gmail pilot blob is unchanged.

## Options considered

### Option A — Best-effort sibling HMAC store with isolated failures

Persist HMAC-sealed allowlisted rows beside the ADR-0014 research file, using
the same campaign directory, grant-derived HMAC key, current-user ACL helper,
atomic tmp+replace, and 90-day retention. Subject class is computed in memory
(`EVENING_NOTE`, `INTRADAY_ALERT`, `OTHER`, `UNKNOWN`). Entry/stop/target are
`PRESENT` / `ABSENT` / `UNOBSERVED`. Gmail `internalDate` is recovered only
when `received_at` matches the existing Eastern formatter; header Date is
`UNOBSERVED`, not invented.

Mandatory `deliver()` order remains inspect, authenticated publish, then
ADR-0014 research persist. Arrival recording is best-effort **after** those
steps. Isolated metadata exceptions become `TELEMETRY_GAP` rows in a
non-critical HMAC-sealed gap file (`arrival-metadata.gap.json`). Gap writes
never raise into the poller. A gap is not a persisted arrival row. Capacity
exhaustion is a gap, not a poll abort. Restart recovers a sealed tmp of the
metadata file; it does not fabricate historical clocks and does not destroy
a tampered committed store.

Benefits: no extra GETs; no certified-pilot rebind; authentic instruction
path remains available when only telemetry fails. Costs: a cadence review
may see explicit holes; another sealed file to retain and ACL.

### Option B — Widen ADR-0014 research records with clock fields

Rejected: research identity HMAC would change; subject class would mix with
research watchlist; historical rows cannot grow clocks without a mailbox
reread.

### Option C — Certified-pilot `internal_ms` field

Rejected for this assignment: it changes the certified Gmail source blob and
would require Dual S+A public-authorization rebind.

### Option D — Fail-closed metadata before checkpoint

Rejected by Operator directive 2026-12-24: optional scheduling metadata must
not independently prevent authentic StatsEdge acquisition, inspection, or
authenticated publication. Losing clocks by checkpointing without a metadata
row is an explicit telemetry gap, not a safety defect, because no accepted
persistence contract requires arrival metadata.

## Decision

Leave blank while status is `Proposed`. Implementation in this descendant
follows revised Option A as Operator-directed source-only development. It is
not production deployment and does not accept this ADR.

## Consequences

Positive: future cadence reviews can use prospective P50/P90 arrival evidence
where recording succeeded, with counted gaps where it did not. Authentic
StatsEdge inspection and publication no longer depend on the sibling store.
Negative: a new sealed file plus a non-critical gap file on the Gmail
campaign path; Operator must later accept this ADR and authorize Windows
deployment separately from polling-cadence change.

## Validation and rollback

Focused offline tests cover Evening Note class, unknown class, missing
timestamp, DST round-trip, duplicate/replay, tmp restart, malformed/tamper
detection without destructive recovery, privacy rejection, capacity-gap
accounting, disk/ACL isolation from publication and checkpoint, unchanged
research fail-closed checkpoint, zero extra injected GETs, Lane 2 injected
handoff compatibility, and no publisher/broker import. Rollback is not
installing the descendant and leaving the six-slot task unchanged.

## Unresolved questions

- Operator acceptance of this ADR.
- Lane 1 integration and later Windows deployment authorization.
- Whether 90-day retention is long enough for a cadence decision.

## Evidence

- Repository: `agentAD25/swing-trading-automation`, ADR-0014 research store
  coarsens `received_at` to a date, access 2026-12-24. Claim: clock times are
  not retained today.
- Module `gmail_readonly_pilot._eastern` formats Gmail `internalDate` as
  `%Y-%m-%d %H:%M:%S %Z` in `America/New_York`. Claim: that stamp can be parsed
  without a new GET when present on `AcquiredMessage.received_at`.
- Accepted ADR-0014: a **research** delivery failure must not mark the
  provider message complete. Claim: that contract does not name arrival
  metadata as required source evidence.

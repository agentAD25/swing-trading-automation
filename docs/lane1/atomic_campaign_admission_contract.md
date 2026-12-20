# Atomic campaign admission contract

- Status: Coordinator contract, not yet Operator-accepted
- Date: 2026-12-20
- Owner: Lane 4 transactional writer
- Consumer: Lane 2 economic eligibility and broker policy
- Parent writer: PR #157 / PR #161 `9708acde9824343bbc823d28dc12fe40854e49d6`
  writer blob `3f416c3945e72d12334bb8827e6a4f5a36a61b41`
- Does not interrupt PR #162

This is not database execution authority, not application-role
certification, and not PAPER POST authority.

## Defect

Accepted ADR-0012 Option A allows at most eight new campaign orders.
Current `record_paper_intent(..., admission_ceiling=...)` counts ticks
matched on `campaign_id + session_id + daily_risk_id`. A new session or
trading day resets that count. Lane 2 demonstrated nine admissions
across three days. An in-memory Lane 2 preflight, including
`MemoryLedger.campaign_ceiling`, is not the durable enforcement
mechanism.

PR #160 and PR #162 do not add campaign-wide atomic admission.
PR #161 documents the existing scoped ceiling and does not implement
the missing guarantee.

`CAMPAIGN_ATOMIC_CEILING_CERTIFIED` on PR #156 remains `False`.
`CAMPAIGN_ADMISSION_UNCERTIFIED` remains the production classification.

## Required interface

Extend the existing writer. Do not add a second ledger.

```python
record_paper_intent(
    connection: object,
    intent: object,
    *,
    event_id: str,
    admission_ceiling: int | None = None,
    campaign_ceiling: int | None = None,
) -> PaperAdmission
```

Semantics:

1. Take the existing `environment + account_namespace + campaign_id`
   advisory transaction lock before counting or inserting.
2. Keep `admission_ceiling` as the scoped daily/session limit.
3. Add `campaign_ceiling` as the campaign-wide new-admission limit
   across sessions and America/New_York days for that
   `account_namespace + campaign_id`.
4. Count only new admissions (`inserted is True` / admission ticks).
   Exact economic replay of an existing unit does not consume another
   slot and must succeed at capacity.
5. Two concurrent contenders for the final slot yield at most one new
   admission. No count-then-unprotected-insert.
6. UNKNOWN and REJECTED do not release capacity unless a later accepted
   policy expressly says so.
7. A new attended session must not reset the campaign ceiling.
8. A different account or campaign identity cannot borrow capacity.
9. `authorizes_submission` stays false. Admission is not dispatch.

Default `campaign_ceiling=None` remains a no-op so existing callers do
not silently open a new policy. Lane 2 must pass `campaign_ceiling=8`
for the accepted campaign after this successor is independently
verified and integrated.

## Required acceptance cases

1. Three valid admissions on day one.
2. Three valid admissions on day two.
3. Two valid admissions on day three.
4. Ninth admission refused.
5. Two concurrent contenders for allocation eight yield at most one
   new admission.
6. Existing exact replay at capacity is idempotent.
7. New attended sessions cannot reset the campaign ceiling.
8. Incorrect account/campaign identity cannot borrow capacity.
9. Unknown broker outcome does not free capacity.
10. Rejected outcome does not free capacity.

Offline fixture tests first. Real PostgreSQL tests use the separate
bounded grant in `docs/lane1/postgres_test_grant_boundaries.md`.

## Handoff boundary

Implement on a successor of PR #157 / PR #161 after PR #162 reaches a
safe specialist pause. Do not rebase, squash, or rewrite #162.
Do not edit Lane 4's active attended-bootstrap branch.

Lane 1 will not merge this successor until independent exact-tree
verification of that SHA/tree and an Operator exact-integration
decision.

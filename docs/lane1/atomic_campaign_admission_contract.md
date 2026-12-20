# Atomic campaign admission contract

- Status: Coordinator contract, not Operator-accepted, not operational
  permission
- Date: 2026-12-20
- Owner: Lane 4 transactional writer
- Consumer: Lane 2 PR #156 `831811655dbedeb3156486cca1ad1664c108ba4d`
- Canonical writer ancestor: PR #157
  `4d2cd4ca99fa447f268f03e6a8c9547314021fd8`
  writer blob `3f416c3945e72d12334bb8827e6a4f5a36a61b41`
- Do not interrupt PR #162 `272a200c13c7f55998c28ef01cb06f2a2c9191ee`

This is not database execution authority, not application-role
certification, and not PAPER POST authority.

## Defect

Accepted ADR-0012 Option A allows at most eight new campaign orders.
Current `record_paper_intent(..., admission_ceiling=...)` counts ticks
matched on `campaign_id + session_id + daily_risk_id`. A new session or
trading day resets that count.

`CAMPAIGN_ATOMIC_CEILING_CERTIFIED` on PR #156 is `False`.
`CAMPAIGN_ADMISSION_UNCERTIFIED` remains the production classification.
The installed writer does not accept `campaign_ceiling`.

## Required public interface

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

Lane 2 already calls `admission_ceiling=3` and, when the installed
writer declares the parameter, `campaign_ceiling=8`. Until the
successor exists that call passes `None`.

Semantics:

1. Take the existing `environment + account_namespace + campaign_id`
   advisory transaction lock before counting or inserting.
2. Keep `admission_ceiling` as the scoped daily/session limit.
3. Add `campaign_ceiling` as the campaign-wide new-admission limit
   across sessions and America/New_York days for that
   `account_namespace + campaign_id`.
4. Count only new admissions. Exact economic replay of an existing
   unit does not consume another slot and must succeed at capacity.
5. Two concurrent contenders for the final slot yield at most one new
   admission.
6. UNKNOWN and REJECTED do not release capacity unless a later accepted
   policy expressly says so.
7. A new attended session must not reset the campaign ceiling.
8. A different account or campaign identity cannot borrow capacity.
9. `authorizes_submission` stays false. Admission is not dispatch.

Default `campaign_ceiling=None` remains a no-op.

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

Implement on a successor of PR #157 after PR #162 reaches a safe
specialist pause. Do not rebase, squash, or rewrite #162.

Lane 1 will not merge that successor until independent exact-tree
verification of that SHA/tree and a later Operator exact-integration
decision naming that SHA. Decision
`LANE1_PR156_RECONCILED_EXACT_INTEGRATION_AUTHORIZED`, if issued, does
not authorize an unknown atomic-writer SHA.

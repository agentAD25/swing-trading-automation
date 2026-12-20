# Lane 4 atomic campaign writer successor

- Status: Smallest remaining Lane 4 implementation handoff
- Date: 2026-12-20
- Owner: Lane 4 transactional writer
- Consumer: already-integrated Lane 2 PR #156
- Canonical writer to extend: blob
  `3f416c3945e72d12334bb8827e6a4f5a36a61b41`
- Do not implement a second ledger.
- Do not treat real PostgreSQL schema or application-role certification
  as this certification.

## Defect

`record_paper_intent` accepts `admission_ceiling` only. It does not
accept `campaign_ceiling`. Accepted ADR-0012 Option A requires:

- three new admissions per America/New_York day
- eight new admissions across the whole campaign

`CAMPAIGN_ATOMIC_CEILING_CERTIFIED` stays False.
`CAMPAIGN_ADMISSION_UNCERTIFIED` remains.

## Required interface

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

Keep the existing advisory lock, daily/session `admission_ceiling`,
idempotent replay, and `authorizes_submission is False`.

## Required cases

1. Eighth new campaign admission is permitted.
2. Ninth new campaign admission is refused.
3. One concurrent final-slot winner.
4. Exact economic replay at capacity does not allocate another slot.
5. Cross-day persistence of the campaign count.
6. Cross-session persistence of the campaign count.
7. Account and campaign isolation.
8. UNKNOWN and REJECTED do not release capacity.

## Out of scope

- Broker POST
- `RUNTIME_ROLE_CERTIFIED` flips
- New PostgreSQL schema
- Editing active PR #162 except as a later Lane 4 successor branch
  from the then-canonical main after any authorized PR #162
  integration

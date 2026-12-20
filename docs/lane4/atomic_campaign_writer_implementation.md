# Atomic campaign PAPER writer implementation

- Recorded: 2026-12-20
- Owner: LANE-4
- Status: source implementation evidence. Not operational certification.
- Parent: `29bc355d860fd833ee644ca06c4e007919f00994` /
  `2709ef8291d15e4a2b488bb1fcdc1a51245c39be`
- Bootstrap classification: `LANE4_ATTENDED_BOOTSTRAP_CERTIFICATION_COMPLETE`
- This note does not set `CAMPAIGN_ATOMIC_CEILING_CERTIFIED`, does not
  authorize PAPER POST, and does not remigrate revision `0004`.

## Bootstrap closure preserved

Workstation receipts already recorded:

- Host `127.0.0.1:5433`, database `swingtrade_receipt_dev`, SID
  `7707684291752896980`, revision `0004_instruction_receipts`
- Bootstrap `COMMITTED_VERIFIED`
- `certify-app-20261220201150` PASSED
- `certify-comb-20261220201150` PASSED
- Executed certification source `27c3320a82fcdfe55a42ba1f6e564ce9283efda9` /
  `34ac2d432ed566e1f47f1f745ed9842288831153`

Those sittings were not rerun. Certification of that older tree is not
transferred to this writer.

## Public interface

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

`campaign_ceiling=None` keeps the prior session-scoped
`admission_ceiling` behavior.

When `campaign_ceiling` is set, new admissions are counted from durable
admission rows for `environment + account_namespace + campaign_id`.
Daily capacity uses `daily_risk_id` across sessions. Campaign capacity
uses every trading day. Exact replay is recognized before either ceiling
check and does not consume another slot. UNKNOWN and REJECTED do not
release capacity. The existing advisory lock on
`environment + account_namespace + campaign_id` is taken before counting.
The caller still owns the transaction. `authorizes_submission` stays
false.

Lane 2 `daily_risk_id` is the America/New_York trading-day token.
`paper_counters()` remains the session-scoped compatibility counter.

## Counting defect found

`paper_counters()` matches `campaign_id + session_id + daily_risk_id`.
That representation resets daily capacity when `session_id` changes and
does not isolate accounts. Campaign enforcement no longer uses that
session match.

## Offline and disposable evidence

Commands were run from this worktree with
`C:\Users\AlphaDrip\AppData\Local\Programs\Python\Python313\python.exe -m pytest --override-ini=addopts= -q`.

- `tests/unit/test_execution_ledger_paper.py`,
  `tests/unit/test_execution_ledger_paper_campaign.py`,
  `tests/unit/test_paper_mode_contract.py`,
  `tests/integration/test_paper_writer_campaign_postgres.py` with the
  disposable grant, attended launcher unit tests, the disposable
  attended-launcher run, and Windows entry tests: 82 passed, 0 failed,
  0 skipped
- Disposable cluster: PostgreSQL 16 on `127.0.0.1:55433`. Direct suite
  used `swingtrade_atomic_writer`. The attended launcher run used
  `swingtrade_receipt_dev` on the same disposable cluster.
- Operational `127.0.0.1:5433` was not opened
- Ruff on the writer and acceptance files: PASS
- `mypy --strict` on the writer and acceptance files: PASS
- `tests/validate_phase1_contracts.py`: PASS
- Full attended TTY password sitting against `5433`: NOT_RUN

Lane 2 files were not edited. After this writer blob changes,
`require_accepted_writer()` fail-closes with `WRITER_IDENTITY_MISMATCH`
until Lane 2 pins the successor blob. `CAMPAIGN_ATOMIC_CEILING_CERTIFIED`
stays False. Two Lane 2 placeholder tests that raise
`ATOMIC_CAMPAIGN_CEILING_BLOCKED` become active once `campaign_ceiling`
exists and need a Lane 2 follow-up.

## Remaining denials

- `CAMPAIGN_ATOMIC_CEILING_CERTIFIED=False`
- `ORDER_DURABILITY_UNAVAILABLE`
- `trading_ready=false`
- Gate C2 denied
- Stage E `NOT_CERTIFIED`
- Stage F `BLOCKED`
- LIVE unauthorized
- `DEP-DB-001` OPEN
- `DEP-DB-002` OPEN

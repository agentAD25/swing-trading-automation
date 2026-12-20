# Bounded PostgreSQL test grants

- Status: Coordinator contract, not yet Operator-accepted
- Date: 2026-12-20
- Empty development inventory remains authoritative. Do not repeat it.
- Target cluster: `127.0.0.1:5433`, SID `7707684291752896980`
- Port 5432 and `postgresql-x64-16` stay untouched

These grants are not issued here. Each sitting needs its own later
Operator decision naming the exact source SHA/tree.

## Distinct sittings

| Sitting | Database | Role | Source | Proves | Does not prove |
| --- | --- | --- | --- | --- | --- |
| R2 historical | `swingtrade_receipt_test` | `swingtrade_test_runner` | PR #154 docs | Test-runner PASS | App role, schema on `receipt_dev` |
| Lane 4 app-role | `swingtrade_receipt_dev` | `swingtrade_app` | PR #157 `tests/integration/test_paper_writer_postgres_app.py` | Two PAPER lifecycles on the runtime role | Broker POST |
| Lane 2 writer consumer | `swingtrade_receipt_test` | `swingtrade_migrator` as proposed by `scripts/lane2_final_writer_postgres_acceptance.ps1` | PR #156 | Consumer against a migrator/test sitting | `swingtrade_app` certification |
| Atomic campaign successor | same cluster, later named | later named | Lane 4 successor of #157/#161 | Cases 1–10 in the atomic contract | Dispatch |

Development bootstrap (PR #160 / #162) does not authorize Lane 2's
test sitting. A migrator or test-runner PASS is not least-privilege
application-role certification.

## Minimum grant fields for any later sitting

- Exact test source SHA/tree and independent PASS
- Target database and execution role
- Allowlisted test module/node ids
- Permitted SQL: SELECT/INSERT and, for `outbox_items` only, UPDATE
- Forbidden: DELETE, TRUNCATE, DDL, CREATE, superuser, port 5432,
  the other database's CONNECT for `swingtrade_app`
- Concurrency and replay coverage
- Preservation of unrelated existing rows
- Attempt budget, expiry, and secret-free evidence
- Stop-and-reconcile on uncertain commit

Lane 2's `swingtrade_receipt_test` / `swingtrade_migrator` sitting, if
later authorized, remains a consumer-compatibility sitting. Lane 4's
`swingtrade_receipt_dev` / `swingtrade_app` sitting remains the
runtime-role sitting. Do not expand M11 by inference.

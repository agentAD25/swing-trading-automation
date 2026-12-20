# Bounded PostgreSQL test grants

- Status: Coordinator contract, not Operator-accepted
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
| Lane 2 writer consumer | `swingtrade_receipt_test` | as proposed by `scripts/lane2_final_writer_postgres_acceptance.ps1` | PR #156 `8318116` | Consumer against a test sitting | `swingtrade_app` certification |
| Atomic campaign successor | same cluster, later named | later named | Lane 4 successor of #157 | Cases 1–10 in the atomic contract | Dispatch |

Lane 2 required later decision:

`OPERATOR_LANE2_FINAL_PAPER_WRITER_CONSUMER_TEST_ONLY_AUTHORIZED`

naming the exact consumer SHA/tree after the atomic writer successor
is independently verified and integrated. PR #156 source integration
does not issue that sitting.

Lane 4 required later decision:

`OPERATOR_LANE4_APP_SYNTHETIC_WRITE_AUTHORIZED`

naming the exact app-role SHA/tree. PR #162 bootstrap does not issue
it. A migrator or test-runner PASS is not least-privilege
application-role certification.

Development bootstrap (PR #160 / #162) does not authorize Lane 2's
test sitting.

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

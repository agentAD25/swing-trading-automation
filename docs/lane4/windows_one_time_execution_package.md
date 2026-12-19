# Windows one-time bootstrap execution package

- Recorded: 2026-12-19
- Lane: LANE-4
- Package version: `LANE4_ONE_TIME_WINDOWS_PACKAGE_V1`
- Status: offline fail-closed package. Not execution authority.

This package is the attended Operator entry. It does not replace
Approach A. It does not edit the protected five-path ADR-0015 source.
It does not pin a production PostgreSQL modulus.

## Entry

`tests/unit/dev_schema_one_time_windows.py`

`operator_entry()` is the single controlled entry. `main()` prints a
machine-readable refusal and exits 2.

The entry verifies:

1. Standing Approach A deny constants
2. Environment-override rejection
3. Exact commit/tree and accepted migration hashes
4. Approach B authorization schema
5. Production trust-anchor pin, currently absent
6. Campaign replay state
7. Dedicated and protected service identity
8. Attended credential source
9. Temporary migrator privileges
10. Application CREATE denial and test-database denial

Any failure returns a stable code. The result records
`database_connected=false`, `migration_executed=false`, and
`privileges_changed=false`.

## Trust root

`PRODUCTION_TRUST_ANCHOR_MODULUS` is `None`. Disposable RSA-3072
fixtures used by tests are labeled `DISPOSABLE_TEST_FIXTURE`. Those
fixtures are not production authority.

## Campaign and reconciliation

A campaign file may move from `NOT_STARTED` to `STARTED` once.
Replay and already-started state are rejected. Ambiguous commit or
partial transaction failure returns
`FAILED_RECONCILIATION_REQUIRED`. There is no automatic retry.

## What this package does not do

It does not start PostgreSQL, collect a password, migrate, grant,
revoke, or write synthetic rows. Decision 2 is still required before
protected five-path Approach B implementation. Decision 3 is still
required before any database sitting.

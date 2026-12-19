# Windows one-time bootstrap execution package

- Recorded: 2026-12-19
- Lane: LANE-4
- Package version: `LANE4_ONE_TIME_WINDOWS_PACKAGE_V1`
- Status: implemented fail-closed package. Not execution authority.

This package is the attended Operator entry. It calls
`migrations_dev.env.invoke_one_time_bootstrap`. It does not replace
Approach A. Decision 2 authorizes this offline implementation. It does
not pin a production PostgreSQL modulus and does not authorize a
PostgreSQL connection.

## Entry

`tests/unit/dev_schema_one_time_windows.py`

`operator_entry()` is the single controlled entry. `main()` observes the
dedicated and protected Windows services, reads the authorization file
from `SWINGTRADE_DEV_SCHEMA_ONE_TIME_AUTHORIZATION`, calls
`operator_entry()`, re-observes service state after the attempt, and
exits 2 unless a later authorized sitting returns `TRANSACTION_CLOSED`.
This package never starts or stops a service.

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
11. Approach B signed authorization, source identity, and campaign claim
12. Dedicated-service restore expectation after a successful sitting

Any failure returns a stable code. Until a later execution sitting is
authorized, the result records `database_connected=false`,
`migration_executed=false`, and `privileges_changed=false`.

## Trust root

`PRODUCTION_TRUST_ANCHOR_MODULUS` is
`migrations_dev.plan.APPROACH_B_TRUST_ANCHOR_MODULUS`, currently `None`.
Disposable RSA-3072 fixtures used by tests are labeled
`DISPOSABLE_TEST_FIXTURE`. Those fixtures are not production authority.

## Campaign and reconciliation

A campaign file may move from `NOT_STARTED` to `STARTED` once.
Replay and already-started state are rejected. Ambiguous commit or
partial transaction failure returns
`FAILED_RECONCILIATION_REQUIRED`. There is no automatic retry.

## What this package does not do

It does not start PostgreSQL, collect a password, migrate, grant,
revoke, or write synthetic rows. A later Operator execution decision,
production trust-anchor pin, campaign path, and evidence path are still
required before any database sitting.

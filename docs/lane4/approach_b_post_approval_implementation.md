# Approach B post-approval implementation specification

- Recorded: 2026-12-19
- Lane: LANE-4
- Status: specification only. Not authorized implementation.

This assignment becomes executable only after Decisions 1 and 2 are
recorded effective. It is bounded implementation, not another
architecture review.

## Owned paths

- `alembic.dev.ini`
- `migrations_dev/__init__.py`
- `migrations_dev/env.py`
- `migrations_dev/plan.py`
- `tests/unit/test_dev_schema_entry.py`

Do not change `migrations/env.py`. Do not change revisions `0001`
through `0004`. Do not create a second database, schema ledger, or
order ledger. Do not modify PR #157.

## Migration source hashes

- `migrations/versions/0001_offline_foundation.py`
  `9d246b4f9293095fc0ccf9e57fcde9cfa7219aa43fe1cc8b4a00fb742176f47a`
- `migrations/versions/0002_canonical_order_intents.py`
  `59d9e475e91eb3c85decff378e46e2ded166801cab72d47be57240b342aff519`
- `migrations/versions/0003_durable_dry_run_observation.py`
  `613cc1bac24a434632191be5dacaef22ae77d73fd43fb16099138f7d0786513e`
- `migrations/versions/0004_instruction_receipts.py`
  `b7393dc3b914c5542482743078ec5bec7e18953f6366f06b28c0bc0a55c3220a`

## Required authorization-verification logic

- Distinct Approach B domain
- Pinned PostgreSQL modulus only
- Exact commit/tree, Windows identity, host, port, database, system
  identifier, executor, administrative actor, revision ceiling, grant
  matrix, one attempt, replay policy, and validity window
- Approach A unsigned and signed paths remain fail-closed
- `STAGE_E_CERTIFIED` remains False
- `DATABASE_EXECUTION_EFFECTIVE` remains False
- `execution_attestation_problem()` remains fail-closed

## One-time campaign state

External path, exclusive lock, `STARTED` before mutation, no return to
`NOT_STARTED`, journal reset rejection, ambiguous outcome requires
reconciliation.

## Windows Operator execution entry

One attended Python entry. Secrets stay in an Operator-controlled local
environment. The package verifies exact integrated SHA/tree, migration
hashes, governance, service identity, target identity, temporary
migrator privileges, exclusive one-shot state, transactional migration
and grants where supported, durable outcome evidence, fresh-connection
verification, and restore of `postgresql-swingtrade-16` to
Stopped / Manual.

Do not run the package merely because it compiles.

## Independent source verifier

A distinct agent returns `INDEPENDENT_EXACT_TREE_PASS` for the
implementation commit and tree. The author does not self-certify.

## Negative-security tests

Wrong host, port, database, cluster identifier, executor; forged
authorization; attacker-controlled public key; wrong source; unauthorized
revision; unapproved privileges; replay; partial failure; ambiguous
commit; missing temporary grants; protected service unchanged;
unauthorized Stage E promotion; missing policy; environment overrides;
commit-acknowledgment loss.

## Exit conditions

Offline tests pass. Ruff and mypy pass where applicable. Independent
exact-tree verification passes. Approach A constants remain closed.
No database operation has run.

## Separate real database execution gate

Decision 3, after the verified executable package exists.

## Acceptance criteria

The implementation is acceptable only when Approach A is unchanged in
effect, Approach B fails closed without the pinned key and signed
one-time authorization, and independent verification has passed. Passing
tests are not execution approval.

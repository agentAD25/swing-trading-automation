# Approach B Decision 3 execution procedure

- Recorded: 2026-12-19
- Status: prepared. Not signed. Not execution authority.

Do not sign this payload against an obsolete commit. Do not sign
against `5ae07b67a821be60e6ed276d630520c935ead1ec` or
`66910695921aef53ea0f14b3221d01845817608f`. Fill `git_commit`,
`git_tree`, and `runtime_sha256` only from the independently verified
final trust-anchor pin commit.

## Target

- `127.0.0.1:5433/swingtrade_receipt_dev`
- System identifier `7707684291752896980`
- Executor `swingtrade_migrator`
- Administrative actor `swingtrade_cluster_admin`
- Application role `swingtrade_app`
- Revision ceiling `0004_instruction_receipts`

Last accepted inventory, not repeated here: revision absent, five
tables absent, application grants absent, test-database CONNECT denied,
dedicated service Stopped/Manual, protected service Running/Automatic.

## Unsigned payload template

The signed document is `{"payload": <this object>, "signature": "<base64>"}`.
The signature is not a payload field.

```json
{
  "administrative_actor": "swingtrade_cluster_admin",
  "campaign_id": "LANE4ONEBOOT",
  "database": "swingtrade_receipt_dev",
  "decision": "OPERATOR_LANE4_DEV_SCHEMA_ONE_TIME_BOOTSTRAP_AUTHORIZED",
  "domain": "SWINGTRADE_PG_DEV_SCHEMA_ONE_TIME_BOOTSTRAP_V1",
  "executor": "swingtrade_migrator",
  "expires_at": "REPLACE_AFTER_FINAL_IDENTITY",
  "git_commit": "REPLACE_WITH_VERIFIED_COMMIT",
  "git_tree": "REPLACE_WITH_VERIFIED_TREE",
  "grants": [
    "GRANT SELECT, INSERT ON domain_events TO swingtrade_app",
    "GRANT SELECT, INSERT ON idempotency_records TO swingtrade_app",
    "GRANT SELECT, INSERT ON order_intents TO swingtrade_app",
    "GRANT SELECT, INSERT, UPDATE ON outbox_items TO swingtrade_app",
    "GRANT SELECT, INSERT ON instruction_receipts TO swingtrade_app"
  ],
  "host": "127.0.0.1",
  "issued_at": "REPLACE_AFTER_FINAL_IDENTITY",
  "maximum_attempts": 1,
  "migration_sha256": {
    "migrations/versions/0001_offline_foundation.py": "9d246b4f9293095fc0ccf9e57fcde9cfa7219aa43fe1cc8b4a00fb742176f47a",
    "migrations/versions/0002_canonical_order_intents.py": "59d9e475e91eb3c85decff378e46e2ded166801cab72d47be57240b342aff519",
    "migrations/versions/0003_durable_dry_run_observation.py": "613cc1bac24a434632191be5dacaef22ae77d73fd43fb16099138f7d0786513e",
    "migrations/versions/0004_instruction_receipts.py": "b7393dc3b914c5542482743078ec5bec7e18953f6366f06b28c0bc0a55c3220a"
  },
  "not_before": "REPLACE_AFTER_FINAL_IDENTITY",
  "policy": "OPERATOR_LANE4_DEV_SCHEMA_ONE_TIME_BOOTSTRAP_POLICY_ACCEPTED",
  "port": 5433,
  "public_key_fingerprint": "REPLACE_WITH_APPROVED_FINGERPRINT",
  "replay_policy": "NO_AUTOMATIC_RETRY",
  "revision_ceiling": "0004_instruction_receipts",
  "revisions": [
    "0001_offline_foundation",
    "0002_canonical_order_intents",
    "0003_durable_dry_run_observation",
    "0004_instruction_receipts"
  ],
  "runtime_sha256": {
    "alembic.dev.ini": "REPLACE_AFTER_FINAL_IDENTITY",
    "migrations_dev/__init__.py": "REPLACE_AFTER_FINAL_IDENTITY",
    "migrations_dev/env.py": "REPLACE_AFTER_FINAL_IDENTITY",
    "migrations_dev/plan.py": "REPLACE_AFTER_FINAL_IDENTITY"
  },
  "system_identifier": 7707684291752896980,
  "windows_identity": "REPLACE_WITH_OPERATOR_WINDOWS_IDENTITY"
}
```

## Attended sitting prerequisites

All must be effective before any connection:

1. Independently verified implementation commit and tree
2. Operator-provisioned public pin, independently verified
3. `OPERATOR_LANE4_DEV_SCHEMA_ONE_TIME_BOOTSTRAP_AUTHORIZED` naming that
   pin commit and tree
4. Separate administrative authorization for temporary migrator
   `CONNECT` and schema `CREATE`
5. Campaign file `NOT_STARTED` at
   `D:\SwingTrade\stage-f-session\dev-schema-bootstrap\approach-b\campaign-state.txt`
6. Evidence directory present for
   `D:\SwingTrade\stage-f-session\dev-schema-bootstrap\approach-b\evidence.jsonl`

No automatic retry after uncertain commit. A `STARTED` or
`FAILED_RECONCILIATION_REQUIRED` campaign is not rerun.

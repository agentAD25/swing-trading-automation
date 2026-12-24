# Lane 4A operational acceptance procedure

Status: prepared, not executed. This assignment did not connect to
operational PostgreSQL, did not read credentials, and did not migrate any
operational cluster.

Use the existing Lane 4 application-role certification and durability
tooling after a later Operator grant. Do not add a second runner.

## Consolidated checks

1. Exact source: commit and tree of the independently certified Lane 4A
   successor.
2. Database target: host, port, database, role, and cluster system
   identifier from the authorized Lane 4 target guard.
3. Existing revision: `alembic_version` is `0004_instruction_receipts` and
   canonical tables are present.
4. Backup: verified restore path for the revision-0004 database.
5. Migration authorization: Lane 1 accepted guarded-chain change plus
   Operator grant. Disposable helpers are not authority.
6. Apply the accepted 0005 path only through the guarded entry point.
7. Least-privilege grants: application role receives `SELECT`, `INSERT`,
   `UPDATE` only.
8. Application-role certification: `DELETE`, `TRUNCATE`, and DDL fail.
9. Durable transaction proof: admitted handoff, outbox row, and submission
   marker survive a new connection after commit.
10. Post-migration reconciliation: receipt, intent, event, outbox, and
    idempotency counts match the pre-migration inventory.
11. Machine-readable evidence: source identity, target identity, revision,
    grant results, reconciliation counts, and `authorizes_submission=false`.

## Stop conditions

- Target identity mismatch
- Revision other than 0004 before apply
- Partial Lane 4A schema
- Application role with DELETE or DDL
- Any LIVE host or LIVE environment
- Missing independent exact-tree PASS for the successor

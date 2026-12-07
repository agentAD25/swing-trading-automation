# Proposed correction: allow exactly revision 0004_instruction_receipts

Status: proposed. This note does not change ADR-0009 or ADR-0010 and does not
authorize executing revision 0004.

## Sentences to amend

ADR-0009, Lane 4 package:

> Allowed revisions stay `0001_offline_foundation`, `0002_canonical_order_intents`, and `0003_durable_dry_run_observation`. Revision `0004` stays refused.

ADR-0010, Lane 4 package:

> The guard stays fail-closed.

## Proposed replacement text

ADR-0009, replace only the two revision sentences with:

> Allowed revisions stay `0001_offline_foundation`, `0002_canonical_order_intents`, `0003_durable_dry_run_observation`, and `0004_instruction_receipts`. `0004_instruction_receipts` is allowed only as the successor of `0003_durable_dry_run_observation`. Every other identifier that starts with `0004` stays refused.

ADR-0010, replace only "The guard stays fail-closed." with:

> The guard stays fail-closed except that one offline source commit may allow exactly `0004_instruction_receipts` to follow `0003_durable_dry_run_observation`. Every other identifier that starts with `0004` stays refused. That source change does not authorize executing the revision.

## Replacement limit

That source commit may edit only `migrations/env.py` and
`tests/unit/test_alembic_target_guard.py`. The owned transaction, host
`127.0.0.1`, port `5433`, role `swingtrade_migrator`, system identifier
`7707684291752896980`, one migration connection, and the port 5432 refusal
stay in force. No other revision, role, or cluster change is included.

Executing `0004_instruction_receipts` still requires a later decision,
`LANE1_POSTGRES_REVISION_0004_EXECUTION_AUTHORIZED`, naming the verified commit,
its tree, and the isolated cluster above. This note does not issue that
decision and does not edit either ADR.

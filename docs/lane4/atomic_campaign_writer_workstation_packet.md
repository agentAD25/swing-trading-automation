# Atomic campaign writer workstation acceptance packet

- Recorded: 2026-12-20
- Owner: LANE-4
- Status: Operator decision recorded. Sitting not executed.
- This packet cannot embed its own commit hash. Use the independently
  verified SHA/tree printed in the Lane 4 handoff.
- Original authorized implementation:
  `5595a5e5cf2d8b53054f0bcde5e8ed71346e0d95` /
  `e55c701b9a1befc0be51cfa8fe2b06cbc51b970b`
- Writer blob: `b84e99908dd4cc3261fe6b5a4cbe49830a5b4c48`
- Prior independent verifier of that implementation:
  `5b89fb6f-13a8-4b87-81cb-c34204878344`
- Operator decision:
  `OPERATOR_LANE4_ATOMIC_CAMPAIGN_WRITER_TEST_ONLY_AUTHORIZED`
- Existing campaign `LANE4ATTND01` is pinned to
  `27c3320a82fcdfe55a42ba1f6e564ce9283efda9` /
  `34ac2d432ed566e1f47f1f745ed9842288831153` and does not cover this
  writer.
- New campaign identity: `LANE4ATWR01`
- New campaign directory:
  `D:\SwingTrade\stage-f-session\dev-schema-bootstrap\attended\atomic-writer-campaign`
- The sitting pins the independently verified authorization-recording
  commit/tree. That recording commit must descend from the original
  authorized implementation, keep the writer blob and 17-node suite
  unchanged, and refuse a dirty worktree.
- Do not remigrate `0004`. Do not reuse a prior invocation ID.
- Do not reset, rewrite, or bypass `LANE4ATTND01`.
- Prior application-role certification does not authorize this sitting.

## Target

- Host: `127.0.0.1`
- Port: `5433`
- Database: `swingtrade_receipt_dev`
- System identifier: `7707684291752896980`
- Role: `swingtrade_app`
- Administrative inspection role: `swingtrade_cluster_admin`
- Revision: `0004_instruction_receipts`

## Permitted SQL

- `SELECT` and `INSERT` on `order_intents`, `domain_events`,
  `idempotency_records`, and `outbox_items`
- `UPDATE` only on `outbox_items`
- `SELECT` on `alembic_version`
- Transactional advisory locks used by the writer

## Denied SQL

- `DELETE`, `TRUNCATE`, DDL, `CREATE`, `UPDATE` on ledger tables other
  than `outbox_items`, superuser writes
- Port `5432`
- `swingtrade_app` CONNECT to `swingtrade_receipt_test`

## Exact test nodes

The attended command runs only these 17 nodes from
`tests/integration/test_paper_writer_campaign_postgres.py`. Extra
modules or nodes are refused.

- `test_target_identity_matches_the_authorized_cluster`
- `test_eight_admissions_commit_and_ninth_is_refused`
- `test_same_day_session_change_cannot_bypass_on_postgres`
- `test_rollback_does_not_consume_capacity`
- `test_unknown_and_rejected_keep_capacity_on_postgres`
- `test_account_isolation_on_postgres`
- `test_concurrent_final_slot_has_one_winner`
- `test_multiple_contenders_cannot_exceed_campaign_limit`
- `test_unrelated_campaign_lock_does_not_block_admission`
- `test_concurrent_exact_replay_stays_idempotent`
- `test_application_role_cannot_delete_or_create`
- `test_unrelated_row_survives_campaign_admission`
- `test_fourth_same_day_admission_is_refused`
- `test_restart_cannot_reset_campaign_capacity`
- `test_separate_campaign_identities_remain_isolated`
- `test_uncertain_commit_requires_fresh_connection_reconciliation`
- `test_writer_has_no_broker_paper_or_live_route`

## Isolation and cleanup

- Each sitting uses bounded unique campaign, account, intent, and
  daily-risk identities.
- Cleanup does not `DELETE`, `TRUNCATE`, or run DDL.
- Unrelated existing rows must remain unchanged.
- Unique identities are the accepted isolation method because the
  application role cannot delete committed rows.

## Sitting constraints

- Maximum attempts: 1
- Campaign window: 72 hours from first reserved invocation
- Initialize, preflight, and inspection do not consume the attempt
- Duplicate invocation IDs are refused
- A completed, failed, or uncertain attempt cannot rerun
- Uncertain retries are refused
- Stop on the first failure
- Preserve unrelated rows
- Stop and reconcile after an uncertain commit
- Restore the dedicated service to Stopped/Manual
- Do not modify `postgresql-x64-16`
- Evidence must be secret-free
- Success: `ATOMIC_WRITER_ACCEPTANCE_COMPLETE` and exit code `0`
- Failure: any node FAIL, identity mismatch, hash mismatch, privilege
  excess, campaign refusal, or service restoration failure
- Failure prints `ATOMIC_WRITER_FAILED` and `NATIVE_EXIT_CODE`

## Durable receipts

- Campaign state:
  `D:\SwingTrade\stage-f-session\dev-schema-bootstrap\attended\atomic-writer-campaign\test-campaign.json`
- History:
  `D:\SwingTrade\stage-f-session\dev-schema-bootstrap\attended\atomic-writer-campaign\test-history.jsonl`
- Service history:
  `D:\SwingTrade\stage-f-session\dev-schema-bootstrap\attended\atomic-writer-campaign\service-history.jsonl`

## Operator entry

Open Windows PowerShell 5.1 normally. Administrator elevation is not
required.

The Operator has issued
`OPERATOR_LANE4_ATOMIC_CAMPAIGN_WRITER_TEST_ONLY_AUTHORIZED` for the
original authorized implementation above. This recording does not
authorize trading, PAPER submission, or LIVE. Replace the hashes with
the independently verified authorization-recording identity:

```powershell
powershell -NoProfile -File D:\SwingTrade\lane4-atomic-writer\tests\unit\attended_bootstrap_operator.ps1 atomic-writer --expected-commit EXPECTED_COMMIT --expected-tree EXPECTED_TREE
```

The command pins source identity, checks migration and acceptance
hashes, verifies the recorded Operator decision and original authorized
source, verifies Windows identity, inspects revision `0004` and
application grants, initializes only `LANE4ATWR01`, runs the allowlisted
suite, and restores the dedicated service. It does not remigrate, reset
`LANE4ATTND01`, or enable broker submission.

The parent console stays open. Passwords are prompted and are not
placed in argv, environment variables, or evidence files.

## Preserved denials

- `CAMPAIGN_ATOMIC_CEILING_CERTIFIED=False`
- `ORDER_DURABILITY_UNAVAILABLE`
- `CAMPAIGN_ADMISSION_UNCERTIFIED`
- `trading_ready=false`
- Gate C2 denied
- Stage E `NOT_CERTIFIED`
- Stage F `BLOCKED`
- LIVE unauthorized

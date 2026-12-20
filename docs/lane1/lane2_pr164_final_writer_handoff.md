# Lane 2 PR #164 final-writer handoff

- Date: 2026-12-20
- Owner: Lane 2 after PR #166 exact integration
- Do not duplicate PR #164 release-evidence engineering
- Not operational PAPER release. Not a broker POST grant.

## Canonical identities

- Current canonical main: `12ab577745f92d542586612555fb702b4268ff99`
- Current canonical tree: `1a5c01bff3a56f03c7918dfb2627e01c313e95e6`
- Writer-source ancestor: `8257bda5ff178f949e5079affe95d01e2a950cbd` /
  `8791a68fdec4453a0726d42b61e6db2a0c7bf949`
- Writer blob: `b84e99908dd4cc3261fe6b5a4cbe49830a5b4c48`
- Original implementation ancestor: `5595a5e5cf2d8b53054f0bcde5e8ed71346e0d95` /
  `e55c701b9a1befc0be51cfa8fe2b06cbc51b970b`
- Interface: `record_paper_intent(..., admission_ceiling=None, campaign_ceiling=None)`
- `authorizes_submission` stays false
- `CAMPAIGN_ATOMIC_CEILING_CERTIFIED` stays False in source until a later
  accepted promotion procedure
- `ACCEPTED_WRITER_BLOB` on canonical main remains
  `3f416c3945e72d12334bb8827e6a4f5a36a61b41` until Lane 2 pins `b84e9990`

## Accepted atomic evidence

Campaign `LANE4ATWR01`, invocation `atomic-20261220225935`, 17 allowlisted
nodes PASSED on `127.0.0.1:5433` / `swingtrade_receipt_dev`.
Classification: `ATOMIC_CAMPAIGN_POSTGRESQL_ACCEPTANCE_ACCEPTED`
(`DEP-DB-005`). This is not signed operational activation. Do not ask
Lane 4 to rerun PostgreSQL certification for this Gmail-only integration.

## Independently documented Lane 2 defects

Over-scoped verifier `b6c3322e-5946-43bf-852f-58f05259147f` recorded
`INDEPENDENT_EXACT_TREE_FAIL` on canonical lifecycle blob `6efebfe8`.
These 11 failures are not passes:

1. `test_lifecycle_persists_confirms_and_stops_before_submit`
2. `test_consumer_digest_cannot_confirm_writer_row`
3. `test_duplicate_economic_identity_does_not_resubmit`
4. `test_conflicting_economic_identity_is_rejected`
5. `test_missing_commit_confirmation_stops`
6. `test_exclusive_attempt_collision_stops`
7. `test_commit_timeout_does_not_submit`
8. `test_executable_statsedge_uses_same_lifecycle`
9. `test_admission_ceiling_blocks_a_fourth_same_day_intent`
10. `test_recover_reads_exact_committed_attempt_state`
11. `test_broker_outcome_cannot_be_reattributed`

Cause: `require_accepted_writer()` still pins `3f416c39` while installed
writer is `b84e9990`. `writer_supports_campaign_ceiling()` is True, but
`CAMPAIGN_ATOMIC_CEILING_CERTIFIED` remains False.

## Required Lane 2 work on PR #164

1. Reconcile PR #164 against canonical main `12ab577` (contains `8257bda`).
2. Update `ACCEPTED_WRITER_BLOB` to `b84e99908dd4cc3261fe6b5a4cbe49830a5b4c48`.
3. Correct the 11 named lifecycle test failures.
4. Replace the two remaining `ATOMIC_CAMPAIGN_CEILING_BLOCKED` placeholder
   tests with actual writer-backed acceptance tests.
5. Confirm `writer_supports_campaign_ceiling()`.
6. Verify daily three-admission and campaign eight-admission limits.
7. Complete release-evidence and Track A/B offline checks with the accepted writer.
8. Obtain a new independent exact-tree PASS of the reconciled SHA.
9. Prepare the separate authorized final consumer sitting if still required.
10. Preserve broker submission refusal until accepted operational release.

Do not repeat completed Alpaca connectivity or basic broker adapter
engineering. Do not create another ledger or signer. Do not infer signed
campaign activation from writer certification. Do not return to broad
design or research.

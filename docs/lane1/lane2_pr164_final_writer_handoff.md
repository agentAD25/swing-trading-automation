# Lane 2 PR #164 final-writer handoff

- Date: 2026-12-20
- Owner: Lane 2 after PR #165 canonical integration
- Do not duplicate PR #164 release-evidence engineering
- Not operational PAPER release. Not a broker POST grant.

## Canonical writer now on main

- Integrated SHA: `8257bda5ff178f949e5079affe95d01e2a950cbd`
- Integrated tree: `8791a68fdec4453a0726d42b61e6db2a0c7bf949`
- Writer blob: `b84e99908dd4cc3261fe6b5a4cbe49830a5b4c48`
- Original implementation ancestor: `5595a5e5cf2d8b53054f0bcde5e8ed71346e0d95` /
  `e55c701b9a1befc0be51cfa8fe2b06cbc51b970b`
- Interface: `record_paper_intent(..., admission_ceiling=None, campaign_ceiling=None)`
- `authorizes_submission` stays false
- `CAMPAIGN_ATOMIC_CEILING_CERTIFIED` stays False in source until a later
  accepted promotion procedure

## Accepted atomic evidence

Campaign `LANE4ATWR01`, invocation `atomic-20261220225935`, 17 allowlisted
nodes PASSED on `127.0.0.1:5433` / `swingtrade_receipt_dev`.
Classification: `ATOMIC_CAMPAIGN_POSTGRESQL_ACCEPTANCE_ACCEPTED`
(`DEP-DB-005`). This is not signed operational activation.

## Required Lane 2 work on PR #164

1. Reconcile PR #164 against canonical main that contains `8257bda`.
2. Pin `require_accepted_writer()` to blob `b84e99908dd4cc3261fe6b5a4cbe49830a5b4c48`.
3. Replace the two remaining `ATOMIC_CAMPAIGN_CEILING_BLOCKED` placeholder
   tests with actual writer-backed acceptance tests.
4. Confirm `writer_supports_campaign_ceiling()`.
5. Verify daily three-admission and campaign eight-admission limits.
6. Verify release-evidence behavior with the accepted writer.
7. Complete focused offline compatibility tests.
8. Obtain fresh independent exact-tree verification of the reconciled SHA.
9. Prepare the separate authorized final consumer sitting if still required.
10. Preserve broker submission refusal until accepted operational release.

Do not repeat completed Alpaca connectivity or basic broker adapter
engineering. Do not create another ledger or signer. Do not infer signed
campaign activation from writer certification.

# Database acceptance reuse after successor changes

Canonical Test A receipts bind commit
`cdb9cbc39a823956f5cd57da19c91fc903ff39cb` and tree
`cf30d66bebd7e97d391b471c21af25e8e6516bb8`.

The evidence contract in `alpaca_paper_evidence.py` requires payload commit
and tree to match the checkout identity. Predecessor receipts therefore do
not bind a successor tree.

Reusable without repeating all 21 database tests:
- Atomic writer blob `b84e99908dd4cc3261fe6b5a4cbe49830a5b4c48`, if unchanged
- Historical release-consumption records classified as acceptance-test records
- Durable operational state established by Monday recovery r2:
  `OPERATIONAL_INTENT_COUNT=0`, `OPERATIONAL_ATTEMPT_COUNT=0`,
  `OPERATIONAL_SUBMISSION_COUNT=0`, `TEST_A_DURABLE_ROWS=0`

Not reusable as successor evidence:
- `final-writer-consumer.json`
- `release-consume.json`
- `runtime-app-role.json`

If the integrated successor evidence contract still requires bound receipts,
refresh those three receipts in one attended sitting after Lane 1
integration. Do not reset counters or delete historical records.

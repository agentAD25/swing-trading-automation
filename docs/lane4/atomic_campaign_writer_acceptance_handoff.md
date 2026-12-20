# Lane 4 atomic-writer acceptance handoff

- Recorded: 2026-12-20
- Owner: LANE-4
- PR: `#165`
- Branch: `cursor/lane4-atomic-campaign-writer`
- Original authorized implementation:
  `5595a5e5cf2d8b53054f0bcde5e8ed71346e0d95` /
  `e55c701b9a1befc0be51cfa8fe2b06cbc51b970b`
- Writer blob remains `b84e99908dd4cc3261fe6b5a4cbe49830a5b4c48`
- Operator decision recorded:
  `OPERATOR_LANE4_ATOMIC_CAMPAIGN_WRITER_TEST_ONLY_AUTHORIZED`
- Campaign: `LANE4ATWR01`, one attempt, 72 hours from first reserved
  invocation
- This handoff cannot embed its own commit hash. Lane 1 must use the
  independently verified SHA/tree from the final candidate.
- Lane 1 retains merge authority. This is not integration approval.

## Bootstrap preservation

PR `#162` workstation evidence remains accepted for schema installation,
application-role certification, and combined persistence on
`27c3320a82fcdfe55a42ba1f6e564ce9283efda9` /
`34ac2d432ed566e1f47f1f745ed9842288831153`. Those sittings were not
rerun. `LANE4ATTND01` was not reset.

## Schema

No schema change. Revision remains `0004_instruction_receipts`.

## Acceptance status

- Atomic writer implementation: present on this branch
- Operator test-only decision: recorded against the original authorized
  implementation and bound to campaign `LANE4ATWR01`
- Disposable PostgreSQL acceptance: source-complete
- Real workstation `127.0.0.1:5433` writer sitting: not executed
- `CAMPAIGN_ATOMIC_CEILING_CERTIFIED=False`

## Integration dependencies

- Lane 1 merge of PR `#165` after independent exact-tree PASS of the
  authorization-recording candidate
- Lane 2 must pin writer blob
  `b84e99908dd4cc3261fe6b5a4cbe49830a5b4c48` after this successor is
  accepted. Until then `require_accepted_writer()` fail-closes with
  `WRITER_IDENTITY_MISMATCH`
- `DEP-DB-001` and `DEP-DB-002` stay OPEN

## Remaining denials

- `ORDER_DURABILITY_UNAVAILABLE`
- `CAMPAIGN_ADMISSION_UNCERTIFIED`
- `trading_ready=false`
- Gate C2 denied
- Stage E `NOT_CERTIFIED`
- Stage F `BLOCKED`
- LIVE unauthorized
- Broker orders submitted: 0

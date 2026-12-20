# Lane 4 atomic-writer acceptance handoff

- Recorded: 2026-12-20
- Owner: LANE-4
- PR: `#165`
- Branch: `cursor/lane4-atomic-campaign-writer`
- Parent implementation: `dfd756d634359c1e308df42b93aa9d1cbbda8d51` /
  `b7f3cace3bcef791a605c35811f8b67b50872269`
- Writer blob remains `b84e99908dd4cc3261fe6b5a4cbe49830a5b4c48`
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
- Disposable PostgreSQL acceptance: source-complete
- Real workstation `127.0.0.1:5433` writer sitting: not executed
- `CAMPAIGN_ATOMIC_CEILING_CERTIFIED=False`

## Integration dependencies

- Lane 1 merge of PR `#165` after independent exact-tree PASS
- Later Operator decision
  `OPERATOR_LANE4_ATOMIC_CAMPAIGN_WRITER_TEST_ONLY_AUTHORIZED`
  naming the exact SHA/tree before any `5433` writer sitting
- After that decision, a later source recording of the decision against
  a new exact SHA/tree, independently verified, before the attended
  command can leave `AUTHORIZATION_MISSING`
- Lane 2 must pin writer blob
  `b84e99908dd4cc3261fe6b5a4cbe49830a5b4c48` after this successor is
  accepted. Until then `require_accepted_writer()` fail-closes with
  `WRITER_IDENTITY_MISMATCH`
- `DEP-DB-001` and `DEP-DB-002` stay OPEN

## Remaining denials

- `ORDER_DURABILITY_UNAVAILABLE`
- `trading_ready=false`
- Gate C2 denied
- Stage E `NOT_CERTIFIED`
- Stage F `BLOCKED`
- LIVE unauthorized
- Broker orders submitted: 0

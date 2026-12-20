# Future attended Windows Gmail deployment packet

- Status: Coordinator preparation only. Not a deploy. Not inspection
  activation. Not a Gmail poll grant.
- Date: 2026-12-20
- Owner: Lane 1 preparation; Lane 3 attended execution later
- Required source after PR #163 exact integration:
  `5a5007f1c54b56854113c3556cfd5fb136388cd0` /
  `37238e7510aef18822dd2e8556c18e74f94d8d95`
- A later combined main that contains this source may substitute only
  when a named Operator deploy grant cites that later exact SHA/tree.

Do not run this packet now. A future Windows source checkout is not an
inspection activation grant.

## Prior investigation, closed

The 311 `assume-unchanged` suspicion was disproven. The reported 235
working-tree mismatches were CRLF-only and LF-normalized to canonical
source. Do not reopen that investigation without new evidence. Do not
perform a standalone CRLF restoration.

## Combine in one later attended sitting

1. Exact integrated PR #163 source, or a later named descendant that
   still contains it.
2. Tracked-file normalization to the canonical LF tree.
3. Raw-byte content verification where runtime integrity rules require
   it.
4. Protected Gmail pilot blob
   `4a193800011f69a96f943a51f75b4627fe8a443a`.
5. Protected standing-authorization JSON blob
   `5010ea6d5269c234c2e83efc0e920c7a9e352321`.
6. Existing checkpoint and HMAC preservation. No reset.
7. Scheduler and poll-budget preservation.
8. Secret-custody protection. No credential print or Git storage.
9. Fail-closed activation state:
   `LANE3_STATSEDGE_INSPECTION_AUTHORIZATION_NOT_YET_EFFECTIVE`.
10. `production_forward_intake_enabled()` remains False until a
    separately named grant.
11. Rollback evidence: current protected checkout identity before the
    sitting, and the restore command to that identity.

## Still required before inspection

- An authentic complete current StatsEdge instruction is not created by
  this packet.
- Economic `OrderIntent` remains unauthorized.
- Dual S+A standing read is live-effective; inspection activation is
  not.

## Prohibitions

- Do not deploy now.
- Do not poll Gmail now.
- Do not enable inspection now.
- Do not change the production checkout in this coordinator sitting.

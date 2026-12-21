# Dual S+A procedure for Lane 3 PAPER economic admission

This procedure does not activate admission. The live public record stays
`LANE3_STATSEDGE_PAPER_ECONOMIC_ADMISSION_NOT_YET_EFFECTIVE` until every
step below is complete for one exact independently verified SHA and tree.

## Tokens (separate)

1. `OPERATOR_ADR0017_STATSEDGE_PAPER_ECONOMIC_ADMISSION_OPTION_A_ACCEPTED`
   Accepts ADR-0017 Option A for that SHA and tree. Inspection ADR-0016
   remains in force until this token is issued.
2. `OPERATOR_LANE3_STATSEDGE_PAPER_ECONOMIC_ADMISSION_AUTHORIZED`
   Flips the public JSON `decision` field. A Lane 2 broker identifier is
   not this token.

## Source S then authorization A

S is the independently verified executable source that contains
`statsedge_economic_admission.py` and the poll publication wiring.

A is a later descendant that updates only:

- `docs/connectivity/gmail-statsedge-economic-admission.json`
- `docs/CURRENT_STATE.md`
- `docs/ENGINEERING_JOURNAL.md`
- ADR-0017 Decision text if still Proposed

A names:

- `decision=OPERATOR_LANE3_STATSEDGE_PAPER_ECONOMIC_ADMISSION_AUTHORIZED`
- `scope=alpaca-paper-one-share-limit-day-buy`
- `host=paper-api.alpaca.markets`
- `instrument=AAPL`
- `side=BUY`
- `quantity=1`
- `order_type=LIMIT`
- `time_in_force=DAY`
- `max_notional=500`
- `revoked=false`
- `integrated_commit` / `integrated_tree` of S
- `verifier=bc-` plus the independent UUID of S
- `not_before` / `expires_at` inside the signed PAPER campaign window
  and not after campaign end

A must itself receive `INDEPENDENT_EXACT_TREE_PASS`. Then Lane 1
integrates S and A together after Test A freeze release. Admission is
live-effective only when A is an ancestor of `origin/main`.

Do not fill instruction-specific fields here. Do not deploy Windows
under this procedure.

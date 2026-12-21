# Monday Test B Operator decisions (Lane 3)

Prepared 2026-12-21. None of these decisions is effective until the
Operator issues the named token for an independently verified exact
commit and tree, that commit is an ancestor of canonical `main`, and
any required Dual S+A public record names that identity.

This packet does not authorize `LIVE`, credentials, Gmail polling,
PostgreSQL writes, or an Alpaca request.

## Ownership split

| Concern | Owner | Decision name |
| --- | --- | --- |
| Source economic admission | Lane 3 | `OPERATOR_LANE3_STATSEDGE_PAPER_ECONOMIC_ADMISSION_AUTHORIZED` |
| Broker PAPER execution policy | Lane 2 | `OPERATOR_LANE2_STATSEDGE_PAPER_ECONOMIC_ADMISSION_AUTHORIZED` (proposed by Lane 2; not Lane 3 authority) |
| Instruction-specific source binding | Lane 3 | `OPERATOR_LANE3_STATSEDGE_PAPER_INSTRUCTION_AUTHORIZED` |
| Instruction-specific broker consume | Lane 2 | `OPERATOR_LANE2_STATSEDGE_PAPER_INSTRUCTION_AUTHORIZED` |
| ADR-0017 Option A | Operator | `OPERATOR_ADR0017_STATSEDGE_PAPER_ECONOMIC_ADMISSION_OPTION_A_ACCEPTED` |
| Canonical integration | Lane 1 | `LANE1_LANE3_STATSEDGE_E2E_PIPELINE_EXACT_INTEGRATION_AUTHORIZED` after Test A freeze release |
| Successor PAPER campaign | Lane 2 | `OPERATOR_LANE2_ALPACA_PAPER_VALIDATION_SUCCESSOR_CAMPAIGN_AUTHORIZED` |
| Actual PAPER submit | Lane 2 public CLI | after all grants effective |

A Lane 2 identifier never admits a Gmail-derived instruction.

## Decision 1 — ADR-0017 Option A

Token: `OPERATOR_ADR0017_STATSEDGE_PAPER_ECONOMIC_ADMISSION_OPTION_A_ACCEPTED`

Binds: exact Lane 3 candidate commit and tree after
`INDEPENDENT_EXACT_TREE_PASS`.

Does not: start PAPER orders, flip production admission, or replace
ADR-0016 inspection labels.

## Decision 2 — Lane 3 economic-admission grant

Token: `OPERATOR_LANE3_STATSEDGE_PAPER_ECONOMIC_ADMISSION_AUTHORIZED`

Public record: `docs/connectivity/gmail-statsedge-economic-admission.json`

Required fields after Dual S+A:

- `decision` equal to the token above
- `scope=alpaca-paper-one-share-limit-day-buy`
- `host=paper-api.alpaca.markets`
- `instrument=AAPL`
- `side=BUY`
- `quantity=1`
- `order_type=LIMIT`
- `time_in_force=DAY`
- `max_notional=500`
- `revoked=false`
- `integrated_commit` / `integrated_tree` of the independently verified
  source that contains `statsedge_economic_admission.py`
- `verifier` of that independent pass
- window that does not outlive the signed PAPER campaign

Inert default remains
`LANE3_STATSEDGE_PAPER_ECONOMIC_ADMISSION_NOT_YET_EFFECTIVE`.

## Decision 3 — Instruction-specific grant

Token: `OPERATOR_LANE3_STATSEDGE_PAPER_INSTRUCTION_AUTHORIZED`

Template: `docs/connectivity/statsedge-paper-instruction-authorization.template.json`

Fill only after an authentic current complete instruction is acquired.
Required bindings:

- authentic `instruction_id`
- canonical `content_digest`
- `source_fingerprint`
- instrument, direction, source-supplied entry
- operator-supplied quantity `1`, LIMIT, DAY
- `signal_at` and `received_at`
- `expires_at` at or before campaign end `1797888816`
- campaign identity
- economic policy token from Decision 2

Do not fabricate these values.

## Decision 4 — Attended Gmail poll (only if still needed)

Token: `OPERATOR_LANE3_MONDAY_TEST_B_ATTENDED_POLL_ONCE_AUTHORIZED`

Use only if scheduled 10:00/14:00 ET polls have not acquired a current
complete instruction and the Operator still wants one extra read-only
`poll-once`. Preserve checkpoint, labels, and four-hour cadence.
Do not recover history.

As of 2026-12-21 10:00 ET the scheduled poll acquired zero messages.
This decision is **not requested** as a substitute for the 14:00 ET
slot. Do not change the four-hour cadence.

## Decision 5 — Canonical freeze release

Token: `OPERATOR_TEST_A_DURABLE_RECONCILIATION_ACCEPTED`

Lane 1 may consolidate this combined #169+#170 candidate only after
Test A submission and durable reconciliation are proven. Lane 3 does
not merge `main`.

## Decision 6 — Successor PAPER campaign (Lane 2-owned)

Token: `OPERATOR_LANE2_ALPACA_PAPER_VALIDATION_SUCCESSOR_CAMPAIGN_AUTHORIZED`

Required because the current campaign expires `2026-12-21T21:33:36Z`.
Lane 3 cannot issue this token. See
`docs/lane3/successor-paper-campaign-contract.md`. Do not re-sign the
existing identity. Maximum duration remains fourteen days.

## Decision 7 — Combined candidate integration (Lane 1)

Token: `LANE1_LANE3_STATSEDGE_E2E_PIPELINE_EXACT_INTEGRATION_AUTHORIZED`

Binds the independently verified combined SHA and tree only. PR #171 is
not in scope. Windows Gmail deploy is a later attended step.

## Safe Dual S+A procedure (after Test A freeze release)

1. Independent exact-tree pass on the Lane 3 candidate.
2. Operator issues Decisions 1 and 2 for that SHA/tree.
3. Authorization descendant updates the public JSON `decision`,
   `integrated_commit`, `integrated_tree`, and `verifier`.
4. Independent pass on the descendant.
5. Lane 1 history-preserving integration.
6. Windows Gmail checkout update is a later attended step and is not
   this candidate.
7. Decision 3 is issued only after a real complete instruction exists.
8. Lane 3 materializes a verified packet to
   `LANE2_STATSEDGE_HANDOFF_PATH`.
9. Lane 2 public CLI performs any real PAPER submission.
10. Confirm durable broker reconciliation.

## Non-decisions

- Do not mark `economic_admission_accepted()` true by editing source to
  `return True`.
- Do not reuse Test A identities.
- Do not extend the fourteen-day PAPER campaign by re-signing.
- Do not include PR #171 unattended PAPER custody in this candidate.
- Do not launch Lane 2 as an unattended broker process.

## Remaining human decisions (single packet)

Issue these tokens in order, each for the exact independently verified
SHA and tree, after the named evidence exists:

1. Lane 2 attended r2 Test A consume-row classification, then
   `OPERATOR_TEST_A_DURABLE_RECONCILIATION_ACCEPTED` only if class C or
   durable broker fill is proven. Lane 3 cannot issue this from PG
   sitting receipts.
2. `OPERATOR_ADR0017_STATSEDGE_PAPER_ECONOMIC_ADMISSION_OPTION_A_ACCEPTED`
3. `OPERATOR_LANE3_STATSEDGE_PAPER_ECONOMIC_ADMISSION_AUTHORIZED` via
   Dual S+A on the independently verified successor SHA/tree
4. `OPERATOR_LANE2_ALPACA_PAPER_VALIDATION_SUCCESSOR_CAMPAIGN_AUTHORIZED`
   with identity `OPERATOR_LANE2_ALPACA_PAPER_VALIDATION_CAMPAIGN_20261221R2`
   activated at `2026-12-21T21:33:36Z`, ending `2027-01-04T21:33:36Z`
5. `LANE1_LANE3_STATSEDGE_E2E_PIPELINE_EXACT_INTEGRATION_AUTHORIZED`
6. `OPERATOR_LANE3_WINDOWS_GMAIL_ECONOMIC_WIRING_DEPLOY_AUTHORIZED`
7. `OPERATOR_LANE3_STATSEDGE_PAPER_INSTRUCTION_AUTHORIZED` only after an
   authentic current complete instruction is acquired
8. Attended Lane 2 public-CLI PAPER submit of that one order

Operating target today is attended release (A), not PR #171 unattended.

Instruction-specific fields stay blank in
`docs/connectivity/statsedge-paper-instruction-authorization.template.json`
until a real instruction exists. Do not copy synthetic E2E identities.

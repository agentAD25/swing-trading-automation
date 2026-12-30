# Lane 2 handoff: fill economics and verified-close runtime wiring

This handoff is not integration approval and not submission authority.
This descendant cannot embed its own hash.

## Identity

- Lane identifier: `LANE-2`
- Workstream name: TradeStation / Broker PAPER execution
- Agent role: Lane 2 specialist
- Branch: `cursor/lane2-fill-economics-wiring`
- Canonical main baseline: `17bd431c0de1c9ae1cc785cb41e19118c87c3167` /
  `5934cdcd674264283674bfa40a8bab95b08246cc`
- Contracts consumed: `lane4.close_capacity.2`, `lane4.execution_economics.2`
- Writer blob: `fd70733ce925f45e12df45fb2daea26f14adff9a`

## Objective and scope

Wire authenticated fill-price observations onto the production PAPER path
and prepare default-denied verified-close runtime wiring. Do not flip
`CLOSE_CAPACITY_POLICY_ACCEPTED`. Do not enable protective routes.

In scope:

- `src/swingtrade/alpaca_paper_fill_economics.py`
- `src/swingtrade/alpaca_paper_verified_close.py`
- `src/swingtrade/alpaca_paper_lifecycle.py`
- focused unit and disposable PostgreSQL tests
- this handoff, `docs/CURRENT_STATE.md`, `docs/ENGINEERING_JOURNAL.md`

Out of scope:

- Lane 4 writer or close-capacity policy acceptance
- Lane 2A orchestration successor `1291924`
- Lane 4A v6 `e40a09e`
- operational database `5433`, installed runtime, Gmail checkout
- broker POST, scheduler activation, LIVE

## Production call chain

Authenticated observations enter:

- `run_lifecycle` immediate FILL / ACKNOWLEDGED persist
- `reconcile_acknowledged_fill`
- `reconcile_published_acknowledged_fill`
- attended CLI `invoke_operational_lifecycle`

Economics bind stored `intent.client_order_id`, digest, account binding,
side, quantity, and order type. The Alpaca `lane2` client id authenticates
the broker observation only. Missing `filled_avg_price` stays unknown.
Caller observation identifiers are not proof.

## Verified close

`VERIFIED_CLOSE_RUNTIME_ENABLED` remains False.
`CLOSE_CAPACITY_POLICY_ACCEPTED` remains False.
Caller `coverage_verified`, cancellation assertions, and observation ids
are refused without nested authenticated broker evidence.

Lane 2 `require_prerequisites` no longer raises `RISK_LIMIT_EXHAUSTED` for
close-only SELL when new-exposure counts are exhausted. ZERO_AVAILABLE_LONG,
OVERSELL_DENIED, and PENDING_CLOSE still apply. When those counts are
exhausted, the close-only path fail-closes with
`VERIFIED_CLOSE_RUNTIME_DENIED` until accepted policy and certified source
exist. `record_paper_intent` still counts unverified SELL.

Realized P&L reconstruction requires a stored `parent_intent_id` from
`record_verified_close_intent`. Close-only SELL admitted through
`record_paper_intent` persists exit averages and leaves realized P&L empty.

## Evidence

- Combined unit regression: 330 passed, 1 skipped
  (`FINAL_WRITER_RECOVERY_PRESENT`)
- Disposable PostgreSQL `127.0.0.1:55433` / `swingtrade_receipt_test`:
  6 passed
- Windows rehearsal: `python -m swingtrade.alpaca_paper_production_runtime`
  `UNATTENDED_REASON=RUNTIME_ROLE_UNCERTIFIED`, submit calls 0, LIVE denied
- Ruff clean on named files
- Strict mypy clean on the three Lane 2 modules
- Independent exact-tree verification is required and is not claimed here

## Remaining dependencies

- Independent exact-tree verification of this successor
- Lane 1 integration grant
- Operator acceptance of Option A before verified-close mutations
- Later Lane 4 coverage-proof successor, Lane 4A v6, and Lane 2A `1291924`
  for combined acceptance

No broker operations, operational database mutation, deployment, scheduler
activation, economic-policy acceptance, or LIVE.

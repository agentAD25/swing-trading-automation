# Lane 1 handoff: primary protected production path and terminal replay

This handoff is not integration approval and not submission authority.
This descendant cannot embed its own hash.

## Identity

- Lane identifier: `LANE-2`
- Branch: `cursor/lane2-primary-protected-production`
- Draft PR: https://github.com/agentAD25/swing-trading-automation/pull/202
- Parent candidate: `962ea95fbe2a9b968e0ba40bb14df4bd5d3d5f47` /
  `b1fb814a9eeb7a3ed51e8681644843287ab41780`
- Canonical main: `05a40c4e769464d89ac2b4b21f2641ec38328045` /
  `509ee0ac6a40bec47c058cd01ebf5019baa84afb`
- Certified producer ancestor: `dc776a96eb5ea22fd259819e4d9abd606f89989b` /
  `f79e323cbd9c8ac7a9d41cd3b87fe4830b5f0b0e`
- Writer blob: `fd70733ce925f45e12df45fb2daea26f14adff9a`
- Identity contract preserved: `lane2.broker_client_order_id.1`

## What this successor repairs

`test_terminal_reconciliation_replay_does_not_submit` failed `NO_LOOKUP`
because already-FILL replay always called `observe_order`. Standalone
terminal replay now returns durable FILL with submit 0 and no lookup.
Protected or nested-receipt parents still re-observe incomplete children.
Complete durable terminal children skip GET. Failed child GET fail-closes.

## Evidence

- Replay tests: `test_terminal_reconciliation_replay_does_not_submit`,
  `test_terminal_close_replay_does_not_submit`
- Production-path AAPL and StatsEdge ACK, parent fill, stop fill, target
  fill, sibling cancel, durable remaining close 0, broker-position
  agreement, additional SELL denial, UNKNOWN, restart
- Source gates remain false
- ADR-0020, ADR-0022, and ADR-0023 remain Proposed

## Remaining decisions

- Operator acceptance of Proposed ADR-0023 before any protective-route grant
- `PRODUCTION_ACTIVATION` remains false
- Lane 3A projection still drops protection
- Lane 4A published identity `lane4a.broker_identity.1` is bound only
  after durable admission proof; primary Track A/B persist still requires
  `identities(order)`
- Lane 2A PR #201 `dadd5fc25bbe3a5654cbf73ec538a43abc6e35a7` is uncertified
- Combined consume still returns `CLOSE_CAPACITY_CONFLICT` on the second
  unverified native reservation after persist writes two child receipts
- See `docs/lane2/LANE2A_PRODUCER_IDENTITY_HANDOFF.md`

## Safety

No broker POST, operational PostgreSQL, credential access, scheduler
change, policy activation, or LIVE. Lane 2 does not self-merge.

# Lane 2A handoff — advanced order management

Lane 3A does not modify broker source. Current Lane 2 StatsEdge consumption
admits AAPL BUY 1 LIMIT DAY entry only.

## Complete approved instruction schema

See `lane3a.completion.1` in `src/swingtrade/lane3a/schema.py`.

## Compatibility matrix

| Feature | Classification |
| --- | --- |
| AAPL BUY 1 LIMIT DAY entry | Supported unchanged |
| Projection to `ExecutableStatsEdgeInstruction` | Adapter required |
| Stop-loss orders | Lane 2-owned implementation required |
| Take-profit orders | Lane 2-owned implementation required |
| Multiple targets | Lane 2-owned implementation required |
| Bracket/OCO lifecycle | Lane 2-owned implementation required |
| Partial fills | Lane 2-owned implementation required |
| Time-based closing | Lane 2-owned implementation required |
| Conditional closing | Lane 2-owned implementation required |
| SELL entry | New economic authorization required |
| Non-AAPL instrument | New economic authorization required |
| Quantity other than 1 | New economic authorization required |
| MARKET orders | New economic authorization required |

A stop or target in an approval email is not protected at Alpaca until the
required broker orders are accepted. Do not emulate protective orders with a
polling loop.

## Entry-order requirements

BUY or SELL only with explicit strategy authorization. Instrument, quantity,
LIMIT/MARKET where permitted, validity, and notional controls. Current
campaign remains AAPL BUY 1 LIMIT DAY unless a later Operator decision
extends it.

## Protective, time, and fill lifecycle

Lane 2A must implement stop/target submission, OCO/bracket, partial-fill
quantity remaining, cancel/replace idempotency, entry cancellation on
expiration, session-end and deadline liquidation, early-close calendar
handling, and restart recovery of scheduled exits.

## Exposure and host

Daily and campaign ceilings remain Lane 2/4. PAPER host only:
`paper-api.alpaca.markets`. `api.alpaca.markets` remains denied.

## Broker acceptance tests required

- Entry accepted on PAPER
- Stop accepted
- Target accepted
- Multi-target remaining quantity
- Partial fill
- Unknown submission reconciliation
- Duplicate callback
- Cancel/replace idempotency
- Session-end exit after restart
- LIVE host rejection

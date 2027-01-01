# Lane 2 primary protected production-path handoff

Owner: Lane 2
Status: specialist candidate, not canonical, not operationally activated
ADR-0020: Proposed, not reinterpreted
ADR-0023: Proposed, not accepted

## Call chain

`python -m swingtrade.alpaca_paper_production_runtime`
→ `run_scheduled_cycle`
→ `dispatch_production`
→ `classify_unattended_sitting` or
  `discover_unattended_statsedge_instruction` /
  `classify_unattended_statsedge_sitting`
→ `invoke_operational_lifecycle`
→ `dispatch_paper_order`
→ `build_paper_order_request`
→ `serialize_bracket` when authenticated stop and single target are present
  and the isolated protective flag is enabled
→ otherwise `serialize_simple_limit_day` when no protection fields exist

Complete protection with source gates disabled returns
`PROTECTIVE_ROUTES_DISABLED` and does not submit unprotected LIMIT DAY.

## Reuse

- Native serializers in `alpaca_paper_broker_serialize`
- Existing Lane 2/4 lifecycle, writer, fill economics, and close-capacity
  producer
- Lane 3A packet fields `stop_loss` and `targets`
- No Lane 2A lifecycle duplicate
- No supplemental Gmail request/reply requirement for a complete
  authenticated instruction

## Identity

See `docs/lane2/LANE4A_BROKER_CLIENT_ORDER_IDENTITY_HANDOFF.md`.
Broker ids remain `lane2…`. `client_<24 hex>` remains rejected.

## Remaining genuine blockers

- Operator acceptance of Proposed ADR-0023 and later protective-route grant
- ADR-0020 remains Proposed
- `PRODUCTION_ACTIVATION=False`
- Timed exit requires a separate grant
- Multiple targets unsupported on native single-target bracket
- Lane 3A `project_executable_instruction` still drops protection
- Lane 4A must call the Lane 2 identity helper; Lane 2 did not change Lane 4A
- Independent exact-tree verification of the published successor

## Safety

No broker POST, operational PostgreSQL, credential access, scheduler
change, policy activation, or LIVE.

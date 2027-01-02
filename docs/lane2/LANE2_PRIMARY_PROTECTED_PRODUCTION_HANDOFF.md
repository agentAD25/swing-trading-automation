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

## Production-path evidence

AAPL protected sitting is `dispatch_production` with explicit `stop_loss`
and `take_profit`. Scheduled `run_scheduled_cycle` remains activate-only
for AAPL and consumes a complete StatsEdge packet when present.
Disposable PostgreSQL tests exercise `dispatch_production` then
`reconcile_published_acknowledged_fill` for ACK, parent fill, stop fill,
target fill, sibling cancel, partial exit, UNKNOWN, remaining close, and
restart.

Unprotected LIMIT DAY, when neither stop nor target is present, is
unprotected execution.

## Terminal replay

Standalone terminal FILL replay does not look up the broker. Protected or
nested-receipt parents re-observe authenticated children while evidence is
incomplete. Complete durable terminal children skip GET. Failed child GET
fail-closes without a second POST.

## Remaining genuine blockers

- Operator acceptance of Proposed ADR-0023 and later protective-route grant
- ADR-0020 remains Proposed and is not reinterpreted
- ADR-0022 remains Proposed; verified close stays default-denied
- `PRODUCTION_ACTIVATION=False`
- Timed exit requires a separate grant (`TIME_EXIT_REQUIRES_SEPARATE_GRANT`)
- Multiple targets unsupported on native single-target bracket
- Lane 3A PR #203 `96a85f56d163a8525f6c621ac5d5297498619bb4` /
  `186aeca3b7562f43a6e45ee80c3bd636ca145dce` still drops protection in
  `project_executable_instruction`; packet `stop_loss`/`targets` remain
- Published Lane 4A v8 `b63e6981834bf96cbd8f38b5e9c8aff73ae3fb20` /
  `bae54a0839b13f21490ebf4f4bdec9c87aaa22ae` consumes
  `lane2.broker_client_order_id.1`. Stored admission bind from `50ee335`
  is preserved. Historical `client_<24 hex>` remains rejected as a broker
  id.
- This successor consumes independently certified Lane 4
  `lane4.close_capacity.7` `70e010a2ca2e1f8d01701b1ac2b9e372d9a53a77` /
  `19dba9a4bea1ee8cacda9c989d2299544d259b10`. Nested bracket receipts
  remain `bracket` with empty coverage group.
- Lane 2A PR #201 `90d36f2a04e36a4582394a3fdfbe99b621613c75` /
  `f902c470c638750b6d043992bf7e78e02e6ee911` still pins producer
  `50ee335` and close-capacity.5. Overlay consume of this producer still
  returns `CLOSE_CAPACITY_CONFLICT` on the second unverified native
  bracket reservation. See
  `docs/lane2/LANE2A_NATIVE_BRACKET_COVERAGE_HANDOFF.md`.
- Independent exact-tree verification of the published successor

## Safety

No broker POST, operational PostgreSQL, credential access, scheduler
change, policy activation, or LIVE.

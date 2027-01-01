# ADR-0023: Primary Lane 2 protected production dispatch

- Status: Proposed
- Date: 2027-01-01
- Sole Phase 1 decider: Human Operator
- Scope: Primary Lane 2 production dispatcher for complete authenticated protection economics
- Supersedes: None
- Superseded by: None

## Context

The scheduled production entrypoint is
`python -m swingtrade.alpaca_paper_production_runtime`. The primary
dispatcher currently serializes unprotected LIMIT DAY only. Native
bracket, OTO, and OCO serializers already exist. Lane 3A forward packets
already emit authenticated `stop_loss` and `targets`. Ignoring those
fields would represent an unprotected fill as protected execution.

ADR-0020 remains Proposed. Its scope is the Lane 2A offline consumer.
Option A refuses protected execution until a later grant. Option B,
projecting protection onto unprotected LIMIT DAY, remains unsafe. This
record does not reinterpret ADR-0020 and does not accept it.

A complete authenticated StatsEdge instruction does not require the
supplemental Gmail request/reply workflow. Incomplete instructions stay
ineligible for protected execution. AAPL fallback protection may be used
only when stop and target are explicitly supplied.

## Safety impact

This proposal does not authorize LIVE, credential use, operational
PostgreSQL mutation, scheduler change, protective-route activation, or a
broker POST. `LANE2A_PROTECTIVE_ROUTES_ENABLED` and
`PRODUCTION_ACTIVATION` stay false. Missing authority fails closed.
Complete protection economics with routes disabled refuse with
`PROTECTIVE_ROUTES_DISABLED` and do not submit unprotected LIMIT DAY.

## Options considered

### Option A

Keep the primary dispatcher on unprotected LIMIT DAY and treat automatic
protection as Lane 2A-only until ADR-0020 is accepted.

### Option B

Connect the existing native bracket serializer to the primary production
dispatcher for complete authenticated stop and single target, refuse
incomplete or multi-target protection, keep source gates disabled, and
require a later Operator grant before any protective POST.

### Option C

Project authenticated stop and target onto the current unprotected LIMIT
DAY path.

## Decision

## Consequences

Option C is unsafe. Option A leaves the demonstrated primary dispatcher
gap open. Option B is the minimum primary-path integration. ADR-0020
stays Proposed and is not silently rewritten as Lane 2A-only forever or
as already accepted. Isolated tests may monkeypatch the protective flag
inside the test process. Source flags remain false.

## Validation and rollback

Acceptance requires production-path evidence through
`dispatch_production` / `run_scheduled_cycle` /
`invoke_operational_lifecycle` / `dispatch_paper_order`, disposable
PostgreSQL, native bracket serialization, remaining-position safety, and
independent exact-tree verification. Rollback is to leave protective
routes disabled and refuse complete protection economics. This Proposed
record does not accept ADR-0020 or ADR-0022 and does not treat source
certification as economic authorization.

## Unresolved questions

- Operator acceptance of this Proposed clarification.
- Operator acceptance of ADR-0020, which this record does not decide.
- Timed exit remains a separate grant; a present time rule fails closed.
- Multiple targets remain unsupported on the native single-target bracket.
- Lane 3A `project_executable_instruction` still drops protection; that
  adapter remains Lane 3A-owned.

## Evidence

- Repository: `src/swingtrade/alpaca_paper_dispatch.py`,
  `src/swingtrade/alpaca_paper_broker_serialize.py`,
  `src/swingtrade/lane3a/projection.py`, accessed 2027-01-01.
- ADR-0020 Proposed, Decision blank, scope Lane 2A offline consumer.
- Alpaca order docs: https://docs.alpaca.markets/docs/orders-at-alpaca
  and https://docs.alpaca.markets/reference/postorder, accessed
  2026-12-30 in the serializer module header. Native equity classes
  include bracket. This citation does not authorize a POST.

# Lane 4 authoritative close-provenance and compatibility handoff

This packet is Lane 4 specialist evidence. It is not canonical integration,
not Option A acceptance, not production activation, and not submission
authority.

## Identities

- Canonical main at assignment refresh:
  `17bd431c0de1c9ae1cc785cb41e19118c87c3167` /
  `5934cdcd674264283674bfa40a8bab95b08246cc`
- Prior provenance successor PR #198:
  `b3e8cbb891fef2c2a19febd52841f2bf5f6a9809` /
  `880aede784e8b7d2b6de75cb735e384eefd33a2d` was not on canonical main
- Close contract: `lane4.close_capacity.5`
- Economics contract: `lane4.execution_economics.2`
- Writer blob remains `fd70733ce925f45e12df45fb2daea26f14adff9a`
- `CLOSE_CAPACITY_POLICY_ACCEPTED = False`
- `CLOSE_CAPACITY_DISPOSABLE_TEST_CONTEXT = False`
- `authorizes_submission` remains false

## Trust boundary

Lane 2 owns authenticated broker-payload parsing. Lane 4 stores durable
receipts on revision `0004_instruction_receipts`. Caller-supplied
provenance labels, `coverage_verified=True`, observation identifiers, and
newly constructed dataclasses are not authentication.

A nested OCO observation is accepted only after durable child receipts
bind account, environment, parent intent and digest, parent broker
identity, child broker and client identities, symbol, instrument, SELL
side, quantity, observation time, and provenance to the parent FILL.
Grouped reservation accounting uses that chain. Terminal release requires
a stored terminal observation that matches the durable child receipt and,
when a close intent exists, the durable close-intent broker observation.

`DISPOSABLE_TEST_OBSERVATION` is refused unless an isolated test process
explicitly enables `CLOSE_CAPACITY_DISPOSABLE_TEST_CONTEXT`. Canonical
and production configuration keep that flag false.

Operational child, nested, and terminal receipts also require
`authenticated_close_capacity_producer()`. That context is trusted-producer
authorization, not broker-origin authenticity. Lane 2 must enter it only
after an authenticated broker read. A caller-created
`ChildBrokerObservation` with provenance `BROKER_OBSERVATION` is refused
outside that context. Late-fill freeze is committed on a controlled
same-engine connection that does not take the campaign lock, so outer
rollback cannot erase it.

## Lane 1

Integration candidate is the independently verified SHA/tree of this
successor. Prerequisites: independent exact-tree PASS, no Boolean flip,
ADR-0022 still Proposed. Activation remains a later named descendant
after Operator decision
`OPERATOR_LANE4_NEW_EXPOSURE_ADMISSION_CEILING_OPTION_A`. Remaining
release dependencies include Lane 2 `.4` producer wiring, Lane 2A
lifecycle consumption, Lane 4A v6 independent certification and
integration, `ORDER_DURABILITY_UNAVAILABLE`, Gate C2 false, and
`trading_ready=false`.

## Lane 2

Producer contract is `docs/lane4/close_capacity_lane2_handoff.md`.
Required order: parent FILL, child receipts from `inspect_child_orders`,
nested observation, reservation, verified close, fill economics, terminal
child receipt, terminal observation, release, fresh-process recovery.
PR #197 `8d0f28497c15e58d19f916af42be22540e3e2772` still consumes
`lane4.close_capacity.2` interfaces and does not persist `.4` child
receipts. Isolated overlay of that consumer against `.4` remains
default-denied (`VERIFIED_CLOSE_RUNTIME_DENIED`). Fill-economics wiring
exists on PR #197 and still requires authenticated observations.

## Lane 2A

Current published head refreshed at
`10baa81f81f0ea67a0d6420fca8c937c11ad2c84` /
`2cf959614489803279d72b1dceb33adfe41e72b5`. Lane 2A source does not yet
call the `.4` reservation or terminal-release interfaces. Nested-OCO
rules remain: a coverage-group string is not native OCO proof. UNKNOWN
and late-fill freeze remain fail-closed.

## Lane 4A

Current successor
`72b0470b7801584492f475ca0b869bf4581ba436` /
`069dbd521356871752e51069d0089b8397b8d3b8` is `lane4a.trade_completion.6`.
Lane 4 close-capacity receipts remain on revision 0004. Disposable
upgrade of a populated 0004 database with the v6 schema preserved
canonical counters and remaining close quantity. Proposed guarded
migration `0005_trade_completion_approval` is still Lane 4A-owned and is
not eliminated by 0004 compatibility. This successor does not introduce a
competing migration.

## Isolated Option A demonstration

Under explicit test-only policy enablement, three daily and eight
campaign new-exposure admissions remain enforced, verified close still
admits when both ceilings are exhausted, unverified SELL cannot bypass
capacity, and forged provenance cannot obtain grouped coverage or
release. Canonical policy remains disabled.

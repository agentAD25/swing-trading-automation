# Lane 4A handoff — Lane 2A durability requirements

Lane 2A does not author migrations. Lane 4A owns schema.

Certified published Lane 4A source inspected read-only:

- Branch: `cursor/db-lane4a-trade-completion-durability`
- Certified commit: `72b0470b7801584492f475ca0b869bf4581ba436`
- Certified tree: `069dbd521356871752e51069d0089b8397b8d3b8`
- Contract: `lane4a.trade_completion.6`
- Consumer module: `swingtrade.lane4a.consumer`
- Independent verifier: `52d8425a-9193-4142-ba02-c49d7a84705f`
- Independent verdict: `INDEPENDENT_EXACT_TREE_PASS`
- Assignment-time v6 publication, now a predecessor:
  `e40a09eb7fc4d133173ca43126865e6e8060cc4e` /
  `09399ddd0a2b8af0ad4f56de147392cea8ba9469`
- Historical v5 identity:
  `d047a300a5b57b27b9e8938143351689a4d3ddb8` /
  `06c5d3589273dd74dc02645e480759ad34552528`
  (`lane4a.trade_completion.5`)
- Trust boundary: `LANE4A_CALLER_BINDINGS_NOT_OPERATIONAL_GRANT`

Do not treat v2, v3, v4, or v5 as the final accounting contract. Do not
import Lane 4A into the installed runtime until Lane 1 integrates the
certified successor. Isolated combined tests may load the certified Lane 4A
source beside Lane 2A.

## Compatible published interfaces

Lane 2A `Lane4ADurabilityAdapter` consumes these typed functions. The caller
owns the PostgreSQL transaction. `authorizes_submission` remains false.

- Authenticated durable approval: `require_authenticated_approval`
- Existing durable admission: `require_existing_admission`
- Isolated protected fixture admission:
  `admit_protected_developmental_handoff`
- Exclusive submission claim: `claim_exclusive_attempt`
- Reconciliation after uncertainty: `claim_reconciliation_attempt`,
  `persist_unknown`, `reconcile_handoff_view`
- Fresh-process reconstruction:
  `reconstruct_fresh_process_lifecycle_view`,
  `read_per_order_accounting`
- Canonical Lane 4 inspection consumed beside those views:
  `lane4.close_capacity.2`, `lane4.execution_economics.2`
- Fill persistence: `persist_fill_event` with optional `fill_price`
- Exit reservation, bind, observation, native OCO, and coverage
- Protection events, parent identity, fill economics, and capacity
  inspection
- Broker/ledger terminal agreement:
  `persist_broker_position_observation`,
  `confirm_broker_ledger_terminal_agreement`

Operational `admit_handoff` still returns `PROTECTION_UNSUPPORTED` for
protected instructions. The execution consumer never calls admission-capable
APIs.

## Remaining Lane 4A / Lane 1 work

- Lane 1 integration of the certified v6 successor
- Guarded operational migration
- Application-role grants
- Option A remains unissued
- Production runtime wiring remains unauthorized

# Lane 4A v5 contract dependency — Lane 2A consumer binding

Certified Lane 4A source inspected read-only:

- Commit: `d047a300a5b57b27b9e8938143351689a4d3ddb8`
- Tree: `06c5d3589273dd74dc02645e480759ad34552528`
- Contract: `lane4a.trade_completion.5`

Lane 2A completed every independently permitted consumer correction. The
following trusted fields or outcomes are absent from the published v5
contract. They are recorded here rather than invented.

## Receipt digest

`lane4a_approval_receipts` stores `approval_receipt_id` and
`economics_digest`. It does not store a separate Lane 2A
`approval_receipt_digest`. Lane 2A binds caller `approval_receipt_digest`
to the stored receipt `economics_digest`.

Reproduction: seed an approved request, present a caller digest of `c` * 64,
and observe `RECEIPT_DIGEST_MISMATCH` unless the caller supplies the stored
receipt digest.

## Raw account identifier

Approval snapshots store `campaign_id`. They do not store raw `account_id`.
Durable account proof after admission is `account_namespace` plus
`account_binding` on `lane4a_execution_handoffs`. Lane 2A compares caller
`account_id` to stored `account_namespace` after admission. A raw account
identifier is not authentication.

## Recovery fields absent from stored economics

Canonical economics do not store `max_notional`,
`economic_authorization_ref`, or `broker_idempotency_identity`. Restart
reconstruction uses stored quantity and limit price only as a structural
bound, marks authorization as `RECOVERED_DURABLE_ADMISSION`, and uses the
stored `client_order_id` as the recovered idempotency identity. Recovery
does not grant new economic authority and does not resubmit.

## Expiration and rejection mapping

`record_broker_observation` accepts paper outcomes `ACKNOWLEDGED`,
`UNKNOWN`, `FILL`, and `REJECTED`. There is no `EXPIRED` paper outcome.
`REJECTED` maps to broker state `CANCELLED`. Lane 2A fails expiration with
`EXPIRATION_OBSERVATION_UNSUPPORTED` and records rejection or cancellation
as durable `CANCELLED` without treating either as a fill.

## Admission ownership

Lane 4A `require_admitted_handoff()` calls `admit_handoff()`. If the
approval is not already `HANDOFF_ADMITTED`, that call creates the
admission. The published v5 consumer facade has no separate
existing-admission retrieval function. Lane 2A therefore uses a read-only
adapter lookup of `lane4a_execution_handoffs` and does not invoke the
admission-capable Lane 4A API. Missing admission is rejected with
`DURABLE_ADMISSION_REQUIRED`. Lane 2A does not mint `handoff_id` or
`intent_id`. After admission exists, caller admission and outbox identities
must match the stored values. Isolated tests may seed admission as fixture
setup. Fixture seeding is not lifecycle admission authority.

## Protected autonomous lifecycle

Lane 4A admission of a protected instruction remains
`PROTECTION_UNSUPPORTED`. Durable v5 persistence of bracket, OTO, or OCO
protection is therefore unavailable. Lane 2A exercises the protected
state machine on `SyntheticDurabilityPort` with a synthetic broker.
That is not operational certification. Combined unprotected v5 tests use
the certified Lane 4A accounting contract, including per-broker-order
`accepted_cumulative_qty`. A local uncommitted Lane 4A v6 working tree is
not an independently certified successor. The published Lane 2 and Lane 4
interfaces are `LANE2_BROKER_INTERFACE.md` and
`LANE4_DURABILITY_INTERFACE.md`.

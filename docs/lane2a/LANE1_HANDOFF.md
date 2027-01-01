# Lane 1 handoff — Lane 2A close-capacity.7 consumer

Status: specialist packet. Not integration approval.
Classification: Lane 2A consumed published Lane 4A v8 original-instruction
identity, independently certified Lane 2 `63d0f19` stored-admission bind,
and independently certified Lane 4 close-capacity.7 native bracket
coverage. Combined producer-to-consumer certification is not claimed.
Two Lane 3 strict-mypy errors remain.
`LANE2A_CLOSE_CAPACITY_V5_AUTONOMOUS_CONSUMER_CERTIFIED` is not claimed.

This packet is evidence. It is not a new Lane 1 assignment.

## Identities

- Parent Lane 2A: `90d36f2a04e36a4582394a3fdfbe99b621613c75` /
  `f902c470c638750b6d043992bf7e78e02e6ee911`
- Parent independent exact-tree FAIL `10868c88-9a28-4865-820e-bfa1220345cf`
  does not transfer.
- Successor SHA/tree: attested after this commit
- Independent verifier of this successor: pending exact-tree review
- Canonical main: `05a40c4e769464d89ac2b4b21f2641ec38328045` /
  `509ee0ac6a40bec47c058cd01ebf5019baa84afb`
- This branch was not rebased.

## Dependency identities

- Certified Lane 2 producer: `63d0f19f49c4ec0162b9642cefa58944501da8ed` /
  `64f8b83a1a00d212d6e0e520212e5dbf9f708f19`
  (`lane2.close_capacity.v5.producer.1`, close blob
  `420c6b68af97f677d1a0c666c77aa9b59a9722e6`, verifier
  `eab75e32-5017-4573-8880-a98cdd90b9ca`)
- Prior certified stored-admission producer:
  `50ee3356aab3a918215538584b3b172751827158` /
  `d79fd7d6392375af7b5bb59b0ed4a8ef513ef9b9`
  verifier `e2b4d817-1aea-4f00-bec8-394c9101c3fb`
- Lane 2 identity producer named by the v8 packet:
  `535386e7a420d5758b02f67028e8a23ee8b659f0` /
  `4b6f25c602a80eda3b60b7204b828203109da60b`
- Certified Lane 4 close-capacity.7:
  `24b2b7fafe19b20f49a6dff450ab9236dfc3b87f` /
  `9c9886a75f37a5f4498b3d0330a34f4d8da67ba3`
  close blob `420c6b68af97f677d1a0c666c77aa9b59a9722e6`
  verifier `25d435fb-5bcd-4492-bde6-ec79f66084c8`
- Published origin Lane 4 docs tip, not independently certified:
  `70e010a2ca2e1f8d01701b1ac2b9e372d9a53a77` /
  `19dba9a4bea1ee8cacda9c989d2299544d259b10`
- Lane 4A v8: `b63e6981834bf96cbd8f38b5e9c8aff73ae3fb20` /
  `bae54a0839b13f21490ebf4f4bdec9c87aaa22ae`
  (`lane4a.trade_completion.8`, `lane2.broker_client_order_id.1`)
  Packet-claimed verifier `4eb5b6e1-0e7e-456d-b46d-2fe046928aca`.
  Parent v7 PASS `82b3c1b9-9617-49af-a465-b3d7ec89b15b` does not transfer.

## Authoritative identity relationship

Valid path for new admissions: Lane 4A v8 stored broker identity equal to
Lane 2 `lane2.broker_client_order_id.1` of the original STATSEDGE
instruction, plus certified Lane 2 `63d0f19`.

Lane 2A supplies:

- `track=STATSEDGE`
- `instruction_id` = original `source_instruction_id`
- `provenance_id` = original `source_content_digest`

Lane 2A reconstructs the stored broker identity. It does not mint a
replacement identity, rewrite historical IDs, accept a `lane2` prefix as
proof, create a second admission, or mint a new identity after an
uncertain attempt.

Historical `client_<24 hex>` and v7 `lane2` plus 32-hex rows remain stored.
Certified `535386e7` persist still requires `identities(order)` broker
equality and therefore cannot recover a historical v7 row. Certified
`50ee335` introduced stored-admission bind after durable proof.
Certified `63d0f19` preserves that bind and is the latest independently
certified producer compatible with both v8 new admissions and historical
stored rows.

DIRECT_AAPL defaults plus stored `intent_id` still produce a different
broker id from the stored v8 identity. That mismatch is reproduced and is
not the production `_producer_order` path.

## Actual production-path call sites

- Original instruction order: `Lane4ADurabilityAdapter._original_instruction_order`
  → `_producer_order`
- Authenticated parse: `parse_individual_order` after certified producer
  module bind
- Producer receipts: `persist_authenticated_broker_receipts`
- Coverage decision: `durable_oco_coverage` from persisted nested
  receipts via `_latest_native_coverage`
- Reservation: `record_close_reservation`
- Recovery: `recover_close_capacity`

Lane 2A does not enter `authenticated_close_capacity_producer()`.

## PostgreSQL evidence

Exclusive disposable database `lane2a_p0_exclusive` on
`127.0.0.1:55434`. Synthetic broker only.

Required suites: 229 passed, 0 failed, 0 skipped.
Historical mismatch reproductions passed.
Ruff passed.

Parse of the stored v8 broker client id succeeds. Original STATSEDGE
fields match the stored identity. Durable bind persists nested bracket
receipts with empty coverage group and two child receipts. Isolated
consume shares authenticated native bracket coverage. Reserved quantity
remains 1. Restart reconstructs that reserved quantity and does not
resubmit. Two independent full-position SELL reservations still return
`CLOSE_CAPACITY_CONFLICT`. Forged coverage is denied.

## Stop and target evidence

Policy-denied automatic target:

- policy: denied
- external broker response: synthetic
- exit fill observed: yes
- sibling cancellation observed: yes
- broker and ledger positions confirmed flat: yes
- durable terminal closure recorded: yes

Policy-denied automatic stop: same six results as the target case.

Isolated test-policy automatic target:

- policy: isolated test policy
- external broker response: synthetic
- exit fill observed: yes
- sibling cancellation observed: yes
- broker and ledger positions confirmed flat: yes
- durable terminal closure recorded: yes

Isolated test-policy automatic stop: same six results as the isolated
target case. Policy denial alone is not treated as proof that an exit
occurred.

## Clean strict mypy

Required command: `py -3 -m mypy src/swingtrade/lane2a --strict`

Result: two remaining Lane 3 errors in
`src/swingtrade/group4_email/signal_eligibility.py` lines 475 and 502.
Direct owner handoff: `docs/lane2a/LANE3_MYPY_HANDOFF.md`.

## Remaining genuine dependencies

- Independently certified Lane 3 correction of the two remaining
  strict-mypy errors
- Independent exact-tree verification of this Lane 2A successor
- Lane 1 integration of published Lane 4A v8, certified Lane 4 `.7`, and
  certified Lane 2 `63d0f19`
- Guarded revision 0005 remains `PROPOSED_REVISION_NOT_AUTHORIZED`
- Production route remains closed
- Economic grants for stops, targets, brackets, and timed exits remain
  unauthorized
- Zero operational mutations

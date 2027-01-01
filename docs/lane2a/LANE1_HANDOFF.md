# Lane 1 handoff — Lane 2A close-capacity.5 consumer

Status: specialist packet. Not integration approval.
Classification: Lane 2A consumed the certified Lane 2 stored-admission
bind. Combined producer-to-consumer certification remains blocked by
Lane 4 close-capacity.5 bracket coverage and two remaining Lane 3
strict-mypy errors.
`LANE2A_CLOSE_CAPACITY_V5_AUTONOMOUS_CONSUMER_CERTIFIED` is not claimed.

This packet is evidence. It is not a new Lane 1 assignment.

## Identities

- Parent Lane 2A: `dadd5fc25bbe3a5654cbf73ec538a43abc6e35a7` /
  `6dbff5aec2771c8abda241bd592bcf9826c2ca62`
- Parent independent exact-tree FAIL does not transfer.
- Successor SHA/tree: attested after this commit
- Independent verifier of this successor: pending exact-tree review
- Canonical main: `05a40c4e769464d89ac2b4b21f2641ec38328045` /
  `509ee0ac6a40bec47c058cd01ebf5019baa84afb`
- This branch was not rebased.

## Dependency identities

- Certified Lane 2 producer: `50ee3356aab3a918215538584b3b172751827158` /
  `d79fd7d6392375af7b5bb59b0ed4a8ef513ef9b9`
  (`lane2.close_capacity.v5.producer.1`, close blob
  `b1a53a43aaeacf90568c4ff12989f469573aec05`, verifier
  `e2b4d817-1aea-4f00-bec8-394c9101c3fb`)
- Lane 4: `5719eb27203596de4a026904acdaf847ab4a0768` /
  `8ba86687b238fd239cb79fd939d244e339fa2787`
  (`lane4.close_capacity.5`, `lane4.execution_economics.2`)
- Lane 4A v7: `b1785bfc851c13638013af5d8aac5573b48398d0` /
  `a2afbf4fc17d930f05028082a5253b474e59628d`
  (`lane4a.trade_completion.7`, `lane4a.broker_identity.1`, verifier
  `82b3c1b9-9617-49af-a465-b3d7ec89b15b`)
- Unpublished Lane 4A successor `b63e6981834bf96cbd8f38b5e9c8aff73ae3fb20`
  / `bae54a0839b13f21490ebf4f4bdec9c87aaa22ae` was inspected and not
  consumed. Independent PASS of v7 does not transfer.

## Authoritative identity relationship

Valid path for this successor: certified Lane 4A v7 stored identities
plus certified Lane 2 `50ee335` durable stored-admission bind.

Lane 4A v7 stores:

- admission `intent_id` = `intent_<24 hex>`
- writer token = `client_<24 hex>` on the PAPER intent
- broker `client_order_id` = `lane2` + sha256(material)[:32]

Lane 2A reconstructs the stored broker identity. Historical
`client_<24 hex>` rows remain stored and fail Lane 2 parse. Historical
v7 identities remain recoverable as stored. Lane 2A does not rewrite
IDs, accept caller aliases, or mint a second submission identity.

The earlier Lane 4A addendum proposal to derive new admission broker
identities from Lane 2 original instruction identity is not required.
Uncertified v8 is not the governing new-admission format.

## Actual production-path call sites

- Authenticated parse: `parse_individual_order` after certified producer
  module bind
- Producer receipts: `persist_authenticated_broker_receipts`
- Coverage decision: `durable_oco_coverage` from persisted nested
  receipts
- Reservation: `record_close_reservation`
- Terminal observation: producer write with reservation ids, then
  `stored_terminal_observation_id`
- Release: `release_close_reservation` using the stored terminal
  observation id when policy is accepted
- Recovery: `recover_close_capacity`
- Lane 4A coverage: `persist_native_oco_evidence` and
  `persist_coverage_evidence` for bracket accounting. Those Lane 4A
  records do not make close-capacity.5 share unverified SELL
  reservations.

Lane 2A does not enter `authenticated_close_capacity_producer()`.

## PostgreSQL evidence

Exclusive disposable database `lane2a_p0_exclusive` on
`127.0.0.1:55434`. Synthetic broker only.

Required suites: 225 passed, 0 failed, 0 skipped.
Historical mismatch reproductions passed.
Ruff passed.

Parse of the stored v7 broker client id succeeds. Durable bind persists
nested bracket receipts and two child receipts. Isolated consume then
fails `CLOSE_CAPACITY_CONFLICT`. Reserved quantity remains 1. Restart
reconstructs that reserved quantity and does not resubmit.

Policy-denied automatic stop and target exits still close without an
Operator SELL. Isolated policy-enabled stop and target confirmation
remain blocked by the bracket coverage conflict.

## Clean strict mypy

Required command: `py -3 -m mypy src/swingtrade/lane2a --strict`

Result: two remaining Lane 3 errors in
`src/swingtrade/group4_email/signal_eligibility.py` lines 475 and 502.
Lane 2 followed-import errors from the certified `50ee335` test files
are resolved on this tree. Direct owner handoff:
`docs/lane2a/LANE3_MYPY_HANDOFF.md`.

## Remaining genuine dependencies

- Lane 4 close-capacity successor that can share coverage for
  authenticated native bracket children, or an independently certified
  equivalent safe operation. See
  `docs/lane2a/LANE4_BRACKET_COVERAGE_HANDOFF.md`.
- Independently certified Lane 3 correction of the two remaining
  strict-mypy errors
- Lane 1 integration of certified Lane 4A v7, Lane 4 `.5`, and the
  certified Lane 2 producer
- Guarded revision 0005 remains `PROPOSED_REVISION_NOT_AUTHORIZED`
- Production route remains closed
- Economic grants for stops, targets, brackets, and timed exits remain
  unauthorized
- Zero operational mutations

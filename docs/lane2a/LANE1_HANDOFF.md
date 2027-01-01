# Lane 1 handoff — Lane 2A close-capacity.5 consumer

Status: specialist packet. Not integration approval.
Classification: independent Lane 2A consumer work is complete on this
successor. Combined producer-to-consumer certification remains blocked
by the Lane 2 producer identity bind and inherited clean strict-mypy
errors.
`LANE2A_CLOSE_CAPACITY_V5_AUTONOMOUS_CONSUMER_CERTIFIED` is not claimed.

This packet is evidence. It is not a new Lane 1 assignment.

## Identities

- Parent Lane 2A: `6818a3220c3e95db689286bd23372f2aaff08fcc` /
  `13d5b6349e8cb55967a8089a187c30ef5b1e82e5`
- Parent independent verifier `0b0f7c1c-0314-4d15-bea0-232f95670af4`
  returned `INDEPENDENT_EXACT_TREE_FAIL`. That FAIL does not transfer.
- Successor SHA/tree: attested after this commit
- Independent verifier of this successor: pending exact-tree review
- Canonical main: `05a40c4e769464d89ac2b4b21f2641ec38328045` /
  `509ee0ac6a40bec47c058cd01ebf5019baa84afb`
- This branch was not rebased.

## Dependency identities

- Certified Lane 2 producer: `dc776a96eb5ea22fd259819e4d9abd606f89989b` /
  `f79e323cbd9c8ac7a9d41cd3b87fe4830b5f0b0e`
  (`lane2.close_capacity.v5.producer.1`, close blob
  `b1a53a43aaeacf90568c4ff12989f469573aec05`, verifier
  `e42dd5b1-e36c-4c88-b154-c82b58098e84`)
- Uncertified Lane 2 PR #202 `35c3a284ad455d527c541a97297db534af53fbb6` /
  `ec8a2a49c519eac66cc923b19d0b10681b5b55e9` was inspected and not
  consumed. Independent exact-tree verification of that successor is not
  claimed. Its `_require_authenticated_observation` bind is unchanged.
- Lane 4: `5719eb27203596de4a026904acdaf847ab4a0768` /
  `8ba86687b238fd239cb79fd939d244e339fa2787`
  (`lane4.close_capacity.5`, `lane4.execution_economics.2`)
- Lane 4A v7: `b1785bfc851c13638013af5d8aac5573b48398d0` /
  `a2afbf4fc17d930f05028082a5253b474e59628d`
  (`lane4a.trade_completion.7`, `lane4a.broker_identity.1`, verifier
  `82b3c1b9-9617-49af-a465-b3d7ec89b15b`)
- Historical Lane 4A v6 remains `72b0470b7801584492f475ca0b869bf4581ba436`
  / `069dbd521356871752e51069d0089b8397b8d3b8`

Lane 4A origin now equals certified v7 `b1785bf` / `a2afbf4f`. Lane 2A
consumes that exact commit.

## Authoritative identity relationship

Lane 4A v7 stores:

- admission `intent_id` = `intent_<24 hex>`
- writer token = `client_<24 hex>` on the PAPER intent
- broker `client_order_id` = `lane2` + sha256(material)[:32]

Lane 2A submits and reconstructs the stored broker identity. It does
not rewrite historical rows and does not mint a second submission
identity.

Certified Lane 2 parse now accepts that stored broker identity.
Producer persist still requires Lane 2 `identities(order)` to equal the
stored admission intent and broker ids. Those values differ. Combined
confirm fails `BROKER_IDENTITY_CONFLICT`. See
`docs/lane2a/IDENTITY_DEFECT_PACKET.md` and
`docs/lane2a/LANE2_PRODUCER_IDENTITY_HANDOFF.md`.

## Actual production-path call sites

- Admission reconstruction:
  `require_existing_admission`, `reconstruct_fresh_process_lifecycle_view`,
  `read_per_order_accounting`
- Authenticated parse: `parse_individual_order` after certified producer
  module bind
- Producer receipts: `persist_authenticated_broker_receipts`
- Reservation: `record_close_reservation` with native OCO
  `coverage_group` equal to the parent broker order id
- Terminal observation: producer write with reservation ids, then
  `stored_terminal_observation_id`
- Release: `release_close_reservation` using the stored terminal
  observation id when policy is accepted
- Recovery: `recover_close_capacity`, `recover_terminal_economics`
- Remaining-position gate: `require_additional_close_admission`

Lane 2A does not enter `authenticated_close_capacity_producer()`.

## Independent engineering completed

- Re-pinned Lane 4A consumption from v6 to certified v7
- Stopped swallowing `CLOSE_CAPACITY_CONFLICT`
- Bound native OCO coverage group from authenticated nested evidence
- Passed reservation ids into producer observations
- Released only with stored terminal observation ids when policy is
  accepted
- Reconstructed durable instruction and admission identities after
  restart
- Required authenticated remaining-position reconciliation before
  additional close admission
- Persisted UNKNOWN / cancel-uncertain freeze without resubmit
- Bound certified observation classes before parse
- Replaced unparseable synthetic child ids with hyphenated fixture ids

## PostgreSQL and remaining-position evidence

Exclusive disposable database `lane2a_p0_exclusive` on
`127.0.0.1:55434`. Other databases on that instance were preserved.
Synthetic broker only.

Required suites: 218 passed, 0 failed, 0 skipped.
Historical 18 mismatch reproductions: 18 passed.
Ruff passed.

Policy-denied automatic stop and target exits still close without an
Operator SELL. Remaining-position tests refuse a missing or mismatched
broker position, refuse oversell after a 0.4 protective fill, refuse
another SELL after a full close, and preserve flat state after restart.
UNKNOWN freeze blocks additional close and does not resubmit.
Release without stored terminal proof remains `CLOSE_CAPACITY_CONFLICT`.

Isolated policy-enabled producer consumption of the actual combined
payload now parses, then fails `BROKER_IDENTITY_CONFLICT`. Recovered
reserved quantity remains 0. Combined receipt, reservation-from-producer,
and terminal-release acceptance therefore remain blocked. Isolated
reservation tests that continue after that conflict are not
producer-receipt acceptance. The passing rejection test is not combined
acceptance.

## Clean strict mypy

Required command: `py -3 -m mypy src/swingtrade/lane2a --strict`

Result: 34 inherited followed-import errors in 3 files. No Lane 2A file
error. Direct owner handoffs:

- `docs/lane2a/LANE2_MYPY_HANDOFF.md`
- `docs/lane2a/LANE3_MYPY_HANDOFF.md`

## Remaining genuine dependencies

- Lane 2 producer bind of stored Lane 4A admission intent and broker
  identities, without rewriting those identities
- Independently certified Lane 2 successor of that bind
- Lane 2 / Lane 3 clean strict-mypy repair of the inherited 34 errors
- Lane 1 integration of certified Lane 4A v7, Lane 4 `.5`, and the
  certified Lane 2 producer
- Guarded revision 0005 remains `PROPOSED_REVISION_NOT_AUTHORIZED`
- Production route remains closed
- Economic grants for stops, targets, brackets, and timed exits remain
  unauthorized
- Zero operational mutations

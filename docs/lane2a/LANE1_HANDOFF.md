# Lane 1 handoff — Lane 2A close-capacity.5 consumer

Status: specialist packet. Not integration approval.
Classification: independent consumer work complete; producer-to-consumer
acceptance blocked. `LANE2A_CLOSE_CAPACITY_V5_AUTONOMOUS_CONSUMER_CERTIFIED`
is not claimed.

## Identities

- Parent Lane 2A: `c9d06521a926f354cc08753e9ebe26f0a6bac532` /
  `6674c9d88a3415c617b6a7c4270682b77d3744b9`
- Canonical main: `8d0f28497c15e58d19f916af42be22540e3e2772` /
  `33228ecaf41386d382309e8d12d2e687c9c02871`
- Lane 4A v6: `72b0470b7801584492f475ca0b869bf4581ba436` /
  `069dbd521356871752e51069d0089b8397b8d3b8`
- Lane 4 PR #198: `5719eb27203596de4a026904acdaf847ab4a0768` /
  `8ba86687b238fd239cb79fd939d244e339fa2787` (`lane4.close_capacity.5`,
  close blob `b1a53a43aaeacf90568c4ff12989f469573aec05`)
- Certified Lane 2 producer: `754d60e4ab1c3567f6d9c0d371e3612d0b3df533` /
  `102fc8aa20540b80e2fc56bed687c649e8093c86`
  (`lane2.close_capacity.v5.producer.1`, close blob
  `33c4a0533b8750ccd5a94aa75c1bb8bb823d241d`)
- Rechecked uncertified PR #199 head:
  `dc776a96eb5ea22fd259819e4d9abd606f89989b` /
  `f79e323cbd9c8ac7a9d41cd3b87fe4830b5f0b0e`
- Successor SHA/tree: attested after this commit
- Independent verifier: pending exact-tree review of the published successor

## Actual reservation and release call sites

- `Lane4ADurabilityAdapter.reserve_close_capacity` →
  `record_close_reservation`
- `Lane4ADurabilityAdapter.release_close_capacity` →
  `release_close_reservation`
- `Lane4ADurabilityAdapter.recover_close_capacity_view` →
  `require_close_capacity_reconciled` and `recover_close_capacity`
- `Lane4ADurabilityAdapter.consume_close_capacity_after_parent_fill` →
  `parse_individual_order` then `persist_authenticated_broker_receipts`
- Lifecycle hooks: `confirm_entry_fill`,
  `persist_durable_broker_held_exit`,
  `_release_canceled_sibling_reservation`

Lane 2A does not enter `authenticated_close_capacity_producer()`.
Lane 4A `reserve_exit_quantity` remains the v6 lifecycle reservation path.
`record_verified_close_intent` is wrapped and unused on the automatic
protective-child path. A later close-only SELL remains a separate
authorization path and stays denied without an approved close price.

## Combined acceptance

Disposable PostgreSQL `127.0.0.1:55434`. Synthetic broker only.

- Automatic target exit: PASS, no Operator SELL
- Automatic stop exit: PASS, no Operator SELL
- Timed exit under isolated grant: resting protection canceled; close
  remains denied (`TIMED_CLOSE_PRICE_UNAUTHORIZED` or `OVERFILL_DENIED`)
- 18 historical mismatch reproductions: PASS
- Policy-denied reservation/release: `CLOSE_CAPACITY_DENIED`
- Isolated unverified reservation replay and duplicate release denial: PASS
- Concurrent unverified reservations: one reserved, no oversell
- Fresh-process restart: PASS
- Missing admission, wrong account, production route, LIVE: denied
- Daily ceiling 3 / campaign ceiling 8 exhaustion: PASS

Required suites: 213 passed, 0 failed, 0 skipped. Ruff passed. Strict mypy
passed.

## Producer-to-consumer blocker

Owner: Lane 2 producer and Lane 4A admission identities.

The actual combined payload uses the Lane 4A writer client id
`client_<digest>`. Lane 2 `parse_individual_order` requires a `lane2`
client id. Reproduction:
`tests/integration/test_lane2a_close_capacity_v5_postgres.py::test_actual_combined_payload_is_rejected_by_lane2_parse`
raises `CLIENT_ORDER_ID_REJECTED`.

The uncertified PR #199 successor `dc776a96` still rejects the same
Lane 4A client id:
`test_uncertified_lane2_successor_still_rejects_lane4a_client_ids`.

A second identity mismatch remains even if the broker client id were
rewritten: Lane 2 `identities(order).intent_id` is not the Lane 4A
admission `intent_id`. Certified producer `754d60e` also still consumes
Lane 4 close blob `33c4a053`, not frozen successor blob `b1a53a43`.

## Remaining gates

- Lane 2 / Lane 4A identity reconciliation before producer receipts can
  bind to the existing durable admission
- Independent certification of Lane 2 successor `dc776a96` if Lane 1
  selects that producer
- Lane 1 integration of certified Lane 4A v6 and Lane 4 `.5`
- Guarded revision 0005 remains `PROPOSED_REVISION_NOT_AUTHORIZED`
- Revision 0004 compatibility does not install the protected v6 schema
- Production route remains closed
- Economic grants for stops, targets, brackets, and timed exits remain
  unauthorized
- Zero operational mutations

# Lane 1 handoff — Lane 2A close-capacity.5 consumer

Status: specialist packet. Not integration approval.
Classification: independent consumer work continues; producer-to-consumer
acceptance remains blocked by the identity defect packet.
`LANE2A_CLOSE_CAPACITY_V5_AUTONOMOUS_CONSUMER_CERTIFIED` is not claimed.

## Identities

- Parent Lane 2A: `efe723994f7a940ca8164c628fb0298ad9f289a2` /
  `fb4dc995b9ddbaaf2af73921f4a1eadc692e4d5d`
- Assignment-time canonical main: `8d0f28497c15e58d19f916af42be22540e3e2772` /
  `33228ecaf41386d382309e8d12d2e687c9c02871`
- Current canonical main: `05a40c4e769464d89ac2b4b21f2641ec38328045` /
  `509ee0ac6a40bec47c058cd01ebf5019baa84afb`
- Lane 4A v6: `72b0470b7801584492f475ca0b869bf4581ba436` /
  `069dbd521356871752e51069d0089b8397b8d3b8`
- Lane 4 PR #198: `5719eb27203596de4a026904acdaf847ab4a0768` /
  `8ba86687b238fd239cb79fd939d244e339fa2787` (`lane4.close_capacity.5`,
  close blob `b1a53a43aaeacf90568c4ff12989f469573aec05`)
- Certified Lane 2 producer: `dc776a96eb5ea22fd259819e4d9abd606f89989b` /
  `f79e323cbd9c8ac7a9d41cd3b87fe4830b5f0b0e`
  (`lane2.close_capacity.v5.producer.1`, close blob
  `b1a53a43aaeacf90568c4ff12989f469573aec05`)
- Reported Lane 2 independent verifier:
  `e42dd5b1-e36c-4c88-b154-c82b58098e84`
- Prior certified producer ancestor: `754d60e4ab1c3567f6d9c0d371e3612d0b3df533` /
  `102fc8aa20540b80e2fc56bed687c649e8093c86`
- Successor SHA/tree: attested after this commit
- Independent verifier: pending exact-tree review of the published successor

This branch was not rebased onto current main.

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

Exclusive disposable PostgreSQL database `lane2a_p0_exclusive` on
`127.0.0.1:55434`. Other databases on that instance were preserved.
Synthetic broker only.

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

Required suites: 214 passed, 0 failed, 0 skipped. The 18 historical
mismatch reproductions passed. Ruff passed. Clean strict mypy failed with
34 inherited followed-import errors. `--follow-imports=silent` is not the
required mypy command.

## Producer-to-consumer blocker

See `docs/lane2a/IDENTITY_DEFECT_PACKET.md`.

The actual combined payload uses the Lane 4A writer client id
`client_<digest>`. Certified Lane 2 `dc776a96` `parse_individual_order`
requires a `lane2` client id. Reproduction:
`tests/integration/test_lane2a_close_capacity_v5_postgres.py::test_actual_combined_payload_is_rejected_by_lane2_parse`
raises `CLIENT_ORDER_ID_REJECTED`.

A second identity mismatch remains even if the broker client id were
rewritten: Lane 2 `identities(order).intent_id` is not the Lane 4A
admission `intent_id`. Lane 2A did not transform, truncate, regenerate,
or accept a second identity.

## Clean strict mypy

Required command: `py -3 -m mypy src/swingtrade/lane2a --strict`

The 34 followed-import errors are inherited baseline errors. They are not
Lane 2A file errors.

Lane 3 owner, blob `f6200ba620fec969f3a26a371f916c777fa8e0d8`, unchanged
on current main and certified Lane 2 `dc776a96`:

- `src/swingtrade/group4_email/signal_eligibility.py:475` assignment
- `src/swingtrade/group4_email/signal_eligibility.py:502` var-annotated

Lane 2 owner, reached through `alpaca_paper_lifecycle` /
`alpaca_paper_campaign` / `alpaca_paper_m13_acceptance._rehearsal()`,
m13 blob `dac85be466b75acdc3262f933bb984d2ed6e36d3`, unchanged on
certified Lane 2 `dc776a96`:

- `tests/unit/test_execution_ledger_correlation.py` lines 131, 229, 386,
  449, 504, 569, 595, 619, 685, 686, 852
- `tests/unit/test_alpaca_paper_attempt.py` lines 287, 346, 366, 381,
  391, 401, 437, 448, 556, 568, 579, 591, 602, 612, 624, 680, 681, 695,
  741, 824, 831

Lane 2A did not edit those files and did not suppress the required
command.

## Remaining gates

- Lane 2 / Lane 4A identity reconciliation before producer receipts can
  bind to the existing durable admission
- Lane 2 / Lane 3 clean strict-mypy repair of the inherited 34 errors
- Lane 1 integration of certified Lane 4A v6, Lane 4 `.5`, and Lane 2
  producer `dc776a96`
- Guarded revision 0005 remains `PROPOSED_REVISION_NOT_AUTHORIZED`
- Revision 0004 compatibility does not install the protected v6 schema
- Production route remains closed
- Economic grants for stops, targets, brackets, and timed exits remain
  unauthorized
- Zero operational mutations

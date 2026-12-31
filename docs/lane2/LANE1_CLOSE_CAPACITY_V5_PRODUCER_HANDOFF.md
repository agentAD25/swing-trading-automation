# Lane 1 handoff: close-capacity v5 authenticated producer

This handoff is not integration approval and not submission authority.
This descendant cannot embed its own hash.

## Identity

- Lane identifier: `LANE-2`
- Branch: `cursor/lane2-close-capacity-v5-producer`
- Draft PR: https://github.com/agentAD25/swing-trading-automation/pull/199
- Canonical main baseline: `8d0f28497c15e58d19f916af42be22540e3e2772` /
  `33228ecaf41386d382309e8d12d2e687c9c02871`
- Previous certified producer: `754d60e4ab1c3567f6d9c0d371e3612d0b3df533` /
  `102fc8aa20540b80e2fc56bed687c649e8093c86`
- Previous producer verifier `e1cbbf28-ce95-4dd7-8647-dc653b4ba7b9`
  certifies `754d60e` only and does not transfer
- Consumed certified Lane 4 successor: `5719eb27203596de4a026904acdaf847ab4a0768` /
  `8ba86687b238fd239cb79fd939d244e339fa2787`
- Lane 4 independent verifier: `5091ac76-38f5-4979-a034-bc155805b256`
  PASS for `5719eb27` / `8ba86687` only
- Contract: `lane4.close_capacity.5`
- Close blob: `b1a53a43aaeacf90568c4ff12989f469573aec05`
- Economics blob: `939dc46c4c7abdb8f186af81ae3dd0eadc00b321`
- Writer blob: `fd70733ce925f45e12df45fb2daea26f14adff9a`
- Lane 4A remains `72b0470b7801584492f475ca0b869bf4581ba436` /
  `lane4a.trade_completion.6` and is not required for 0004 receipts
- Lane 2A published: `c9d06521a926f354cc08753e9ebe26f0a6bac532` /
  `6674c9d88a3415c617b6a7c4270682b77d3744b9`, still `lane4.close_capacity.2`

GitHub PR #198 body remains stale and is not certification evidence.
`5719eb27` is the current PR #198 head. No later Lane 4 successor was
published at reconciliation time.

## Why Lane 4 `.5` is on this candidate

Canonical main still contains `lane4.close_capacity.2`. The producer cannot
compile or persist `.5` receipts without the certified Lane 4 APIs. This
candidate consumes those APIs through a history-preserving merge of
`5719eb27` and does not duplicate or edit the Lane 4 writer. Previous
certified producer commit `754d60e` remains an ancestor. Lane 1 owns later
history-preserving combination with PR #198.

## Production call chain

1. `observe_client_order` authenticates the parent lookup, then nested
   `GET /v2/orders/{id}?nested=true`.
2. `parse_individual_order` retains `order_class` and nested legs.
3. Durable parent FILL is committed.
4. Fill economics persist on the existing PR #197 path.
5. `persist_authenticated_broker_receipts` requires
   `IndividualOrderObservation`, inspects children including authenticated
   quantity, enters `authenticated_close_capacity_producer()`, persists
   sibling fills before reduced remaining quantity, and calls Lane 4
   receipt APIs plus `require_close_capacity_reconciled`.
6. Scheduled `run_scheduled_cycle` still calls
   `reconcile_published_acknowledged_fill`.

## Transaction and rollback

Parent FILL commits first. Receipt writes use a later caller-owned
transaction. Receipt failure does not roll back parent FILL. Late-fill
freeze uses Lane 4 NullPool persistence and survives outer rollback and
caller pool exhaustion. `LedgerUnavailable` is not freeze evidence.

## Authorization

- `CLOSE_CAPACITY_POLICY_ACCEPTED=False`
- `VERIFIED_CLOSE_RUNTIME_ENABLED=False`
- Protective routes disabled
- Production activation disabled
- LIVE denied

## Remaining external dependencies

- Lane 1 integration of certified Lane 4 PR #198 `.5` onto canonical main
- Operator Option A acceptance before production receipt writes succeed
- Lane 2A reservation/release consumption of durable `.5` receipts; current
  published Lane 2A `c9d06521` still inspects `.2`
- Independent exact-tree verification of this successor; earlier producer
  verifier `e1cbbf28` does not certify the reconciled tree
- Exact integration requirement: history-preserving Lane 1 combination of
  this producer successor with certified Lane 4 `5719eb27` onto canonical
  `8d0f284`, without self-merge by Lane 2

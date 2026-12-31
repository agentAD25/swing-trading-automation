# Lane 1 handoff: close-capacity v5 authenticated producer

This handoff is not integration approval and not submission authority.
This descendant cannot embed its own hash.

## Identity

- Lane identifier: `LANE-2`
- Branch: `cursor/lane2-close-capacity-v5-producer`
- Canonical main baseline: `8d0f28497c15e58d19f916af42be22540e3e2772` /
  `33228ecaf41386d382309e8d12d2e687c9c02871`
- Consumed certified Lane 4 successor: `22ebe0859ad02b70e761a130b2130b9915c3cb01` /
  `9bd9788e9a04d4aae32fd911f5b6cb3cc557c0e1`
- Contract: `lane4.close_capacity.5`
- Close blob: `33c4a0533b8750ccd5a94aa75c1bb8bb823d241d`
- Writer blob: `fd70733ce925f45e12df45fb2daea26f14adff9a`
- Lane 4A remains `72b0470b7801584492f475ca0b869bf4581ba436` /
  `lane4a.trade_completion.6` and is not required for 0004 receipts

## Why Lane 4 `.5` is on this candidate

Canonical main still contains `lane4.close_capacity.2`. The producer cannot
compile or persist `.5` receipts without the certified Lane 4 APIs. This
candidate consumes those APIs and does not duplicate or edit the Lane 4
writer. Lane 1 owns later history-preserving combination with PR #198.

## Production call chain

1. `observe_client_order` authenticates the parent lookup, then nested
   `GET /v2/orders/{id}?nested=true`.
2. `parse_individual_order` retains `order_class` and nested legs.
3. Durable parent FILL is committed.
4. Fill economics persist on the existing PR #197 path.
5. `persist_authenticated_broker_receipts` requires
   `IndividualOrderObservation`, inspects children, enters
   `authenticated_close_capacity_producer()`, and calls Lane 4 receipt APIs.
6. Scheduled `run_scheduled_cycle` still calls
   `reconcile_published_acknowledged_fill`.

## Authorization

- `CLOSE_CAPACITY_POLICY_ACCEPTED=False`
- `VERIFIED_CLOSE_RUNTIME_ENABLED=False`
- Protective routes disabled
- Production activation disabled
- LIVE denied

## Remaining external dependencies

- Lane 1 integration of certified Lane 4 PR #198 `.5` onto canonical main
- Operator Option A acceptance before production receipt writes succeed
- Lane 2A reservation/release consumption of durable receipts
- Independent exact-tree verification of this successor

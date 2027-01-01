# Lane 2A handoff — authoritative admission-to-broker identity binding

This packet is specialist evidence. It is not integration approval.
Lane 1 mediation is not required for routine consumption of this file.

## Source identity

- Branch: `cursor/db-lane4a-trade-completion-durability`
- Parent certified v6: `72b0470b7801584492f475ca0b869bf4581ba436` /
  `069dbd521356871752e51069d0089b8397b8d3b8`
- Parent verifier: `52d8425a-9193-4142-ba02-c49d7a84705f`
  (`INDEPENDENT_EXACT_TREE_PASS` does not transfer)
- Successor SHA/tree: attested after this commit
- Independent verifier: attested after exact-tree verification
- Certified Lane 2 producer inspected:
  `dc776a96eb5ea22fd259819e4d9abd606f89989b` /
  `f79e323cbd9c8ac7a9d41cd3b87fe4830b5f0b0e`
- Frozen Lane 4 inspected read-only:
  `5719eb27203596de4a026904acdaf847ab4a0768`

## Final contract version

- `lane4a.trade_completion.7`
- Identity construction: `lane4a.broker_identity.1`
- Compatibility: v6 lifecycle interfaces remain. New admissions change
  `AdmissionResult.client_order_id` from `client_<24 hex>` to the stored
  `lane2…` broker identity. Consumers pinned to v5 or v6 must re-pin.
- `authorizes_submission=false`
- `may_resubmit=false`

## Authoritative identity construction

New eligible admissions bind:

```
writer_client_order_id = canonical_token("client", intent_id)   # client_<24 hex>
broker client_order_id = "lane2" + sha256(material)[:32]
```

`material` is `lane4a.broker_identity.1` joined with:

- original `source_instruction_id`
- `completion_revision`
- `approval_receipt_id`
- `economics_digest`
- `account_namespace` and `account_binding`
- `campaign_id` and `campaign_binding`
- PAPER `environment`
- `intent_id`

The broker identity is restart-stable. Duplicate approval returns the
stored identity and does not mint a second submission identity.

The writer token stays on the PAPER intent. Do not submit the writer
token to Alpaca. Do not persist the writer token as the broker id.

## Admission and reconstruction interfaces

- `admit_handoff` / `admit_protected_handoff` /
  `admit_protected_developmental_handoff`
- `load_existing_admission` / `require_existing_admission`
- `reconstruct_fresh_process_lifecycle_view`
- `AdmissionResult.client_order_id` — stored broker identity
- `AdmissionResult.writer_client_order_id` — persistence writer token
- `AdmissionResult.identity_class` — `AUTHORITATIVE_BROKER` or
  `HISTORICAL_WRITER_TOKEN`

Reconstruction recomputes the authoritative identity from stored durable
material and fail-closes on mismatch. Cross-account, cross-campaign, and
non-PAPER environment grants are rejected.

## Historical compatibility rules

- Historical `client_<24 hex>` rows remain intact.
- Do not rewrite, truncate, or alias those rows.
- Reconstruction returns the stored historical identity.
- A later manufactured `lane2` alias is not proof of a historical row.
- ENTRY fills must match the stored identity for that admission.
- UNKNOWN remains frozen. Replay does not create a second identity.

## Expected producer behavior

Certified Lane 2 `serialize_simple_limit_day` and
`parse_individual_order` accept a new Lane 4A admission
`client_order_id`. The same producer rejects historical `client_<24 hex>`
values with `CLIENT_ORDER_ID_REJECTED`. Lane 2 parse is not weakened.
Lane 2A must not rewrite, truncate, or accept a second identity.

## Migration implications

Existing `lane4a_execution_handoffs.client_order_id` and
`broker_idempotency_identity` store the broker identity for new rows.
No new column is required. Proposed 0005 remains review-only. Do not
apply operational migrations from this packet.

## Integration test evidence

Disposable PostgreSQL `127.0.0.1:55434` / `lane4a_disposable`:

- `tests/integration/test_lane4a_identity_binding_postgres.py`
- historical Lane 4A lifecycle suite
- 128 passed in the Lane 4A unit plus disposable PostgreSQL set

The identity tests invoke certified Lane 2 producer serialize and parse
from `D:\SwingTrade\lane2-dc776a96-readonly`.

## Remaining Lane 2A wiring

Certified Lane 2A `1291924b` pins v5. Uncertified successor `1a125d84`
pins v6. Combined adapter execution remains Lane 2A-owned after this
Lane 4A identity is independently certified.

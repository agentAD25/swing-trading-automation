# Lane 2A handoff — consume Lane 2 original-instruction identity

This packet is specialist evidence. It is not integration approval.
Lane 1 mediation is not required for routine consumption of this file.

## Source identity

- Branch: `cursor/db-lane4a-trade-completion-durability`
- Parent certified v7: `b1785bfc851c13638013af5d8aac5573b48398d0` /
  `a2afbf4fc17d930f05028082a5253b474e59628d`
- Parent verifier: `82b3c1b9-9617-49af-a465-b3d7ec89b15b`
  (`INDEPENDENT_EXACT_TREE_PASS` does not transfer)
- Successor SHA/tree: attested after this commit
- Independent verifier: attested after exact-tree verification
- Certified Lane 2 identity producer:
  `535386e7a420d5758b02f67028e8a23ee8b659f0` /
  `4b6f25c602a80eda3b60b7204b828203109da60b`
- Lane 2 identity verifier: `f7602991-d20b-45d1-949f-b27a33e7235d`
- Certified Lane 2 parse producer:
  `dc776a96eb5ea22fd259819e4d9abd606f89989b` /
  `f79e323cbd9c8ac7a9d41cd3b87fe4830b5f0b0e`
- Frozen Lane 4 inspected read-only:
  `5719eb27203596de4a026904acdaf847ab4a0768`

## Final contract version

- `lane4a.trade_completion.8`
- Identity construction: `lane2.broker_client_order_id.1`
- Compatibility: v6 lifecycle interfaces remain. New admissions mint the
  Lane 2 `.1` broker identity of the original instruction. Consumers
  pinned to v5, v6, or v7 must re-pin.
- `authorizes_submission=false`
- `may_resubmit=false`

## Authoritative identity construction

New eligible admissions bind:

```
writer_client_order_id = canonical_token("client", intent_id)   # client_<24 hex>
original_instruction_identity = sha256(
  "lane2.paper.instruction.v2|alpaca_paper|STATSEDGE|"
  + source_instruction_id + "|" + source_content_digest + "|"
  + campaign_id + "|" + account_namespace
)
broker client_order_id = "lane2" + original_instruction_identity
```

Field contract coordinated with Lane 2 `instruction_identity` and Lane 2A
STATSEDGE lifecycle:

| Field | Value |
| --- | --- |
| algorithm | `lane2.paper.instruction.v2` |
| environment | `alpaca_paper` |
| track | `STATSEDGE` |
| instruction id | original `source_instruction_id` |
| provenance | original `source_content_digest` |
| campaign | grant `campaign_id` |
| account | grant `account_namespace` (`account_synthetic` in fixtures) |

The stored admission intent id is not the original instruction id.
A `lane2` prefix is not proof. Duplicate approval returns the stored
identity and does not mint a second submission identity.

The writer token stays on the PAPER intent. Do not submit the writer
token to Alpaca. Do not persist the writer token as the broker id.

## Admission and reconstruction interfaces

- `admit_handoff` / `admit_protected_handoff` /
  `admit_protected_developmental_handoff`
- `load_existing_admission` / `require_existing_admission`
- `reconstruct_fresh_process_lifecycle_view`
- `AdmissionResult.client_order_id` — stored broker identity
- `AdmissionResult.writer_client_order_id` — persistence writer token
- `AdmissionResult.original_instruction_id` — original source instruction
- `AdmissionResult.original_instruction_identity` — Lane 2 instruction identity
- `AdmissionResult.broker_identity_contract` — `lane2.broker_client_order_id.1`
- `AdmissionResult.identity_class` — `AUTHORITATIVE_BROKER`,
  `HISTORICAL_V7_BROKER`, or `HISTORICAL_WRITER_TOKEN`

Reconstruction recomputes the stored class from durable material and
fail-closes on mismatch. Cross-account, cross-campaign, and non-PAPER
environment grants are rejected.

## Historical compatibility rules

- Historical `client_<24 hex>` rows remain intact.
- Historical v7 `lane2` plus 32-hex rows remain intact.
- Do not rewrite, truncate, or alias those rows.
- Reconstruction returns the stored historical identity.
- Replay of a v7 row does not mint `.1`.
- A later manufactured `lane2` alias is not proof of a historical row.
- ENTRY fills must match the stored identity for that admission.
- UNKNOWN remains frozen. Replay does not create a second identity.

## Expected producer behavior

Certified Lane 2 `535386e7` persist keeps a stored PAPER intent only when
the supplied order is the original STATSEDGE instruction and the broker
id equals `.1` of that order. New Lane 4A admissions satisfy that bind.
v7 stored identities and prefix-only values fail `BROKER_IDENTITY_CONFLICT`.
Certified parse `dc776a96` still accepts a new admission `client_order_id`
and rejects historical `client_<24 hex>` values.

Lane 2A `_producer_order` still supplies `instruction_id=intent.intent_id`
and default DIRECT_AAPL. That remaining mismatch is Lane 2A-owned.
Lane 2A must supply the original instruction id, STATSEDGE track, and
source content digest. Lane 2A must not rewrite stored identities.

## Migration implications

Existing `lane4a_execution_handoffs.client_order_id` and
`broker_idempotency_identity` store the broker identity for new rows.
Original instruction fields are already durable on the approval, idea,
and handoff path. No new column is required. Proposed 0005 remains
review-only. Do not apply operational migrations from this packet.

## Integration test evidence

Disposable PostgreSQL `127.0.0.1:55434` / `lane4a_disposable`:

- `tests/integration/test_lane4a_identity_binding_postgres.py`
- mismatch, restart, and duplicate-denial producer bind against Lane 2
  `535386e7`
- 132 passed in the Lane 4A unit plus disposable PostgreSQL set

The identity tests invoke certified Lane 2 parse from
`D:\SwingTrade\lane2-dc776a96-readonly` and certified Lane 2 persist
from `D:\SwingTrade\lane2-p0-identity-bind`.

## Remaining Lane 2A wiring

Certified Lane 2A `1291924b` pins v5. Current Lane 2A `dadd5fc2` pins
v7. Combined adapter execution and `_producer_order` original-instruction
supply remain Lane 2A-owned after this Lane 4A identity is independently
certified.

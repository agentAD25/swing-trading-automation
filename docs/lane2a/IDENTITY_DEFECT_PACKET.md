# Lane 2A identity defect packet

Status: specialist defect packet. Not a contract change. Not integration
approval. Lane 2A does not rewrite, truncate, regenerate, or accept a
second identity.

## Exact signatures

Lane 4A admission (`src/swingtrade/lane4a/admission.py`):

```
intent_id = canonical_token("intent", receipt)
client_order_id = canonical_token("client", intent_id)
```

`canonical_token` returns `{prefix}_{sha256[:24]}`.

Lane 4A fill accounting (`src/swingtrade/lane4a/accounting.py`):

```
if event.role == "ENTRY" and event.client_order_id != str(row["client_order_id"]):
    raise TradeCompletionDurabilityRejected("BROKER_IDENTITY_CONFLICT")
```

Lane 2 broker parse (`alpaca_paper_broker_read._lane2_id` /
`parse_individual_order`):

```
if not _lane2_id(client):
    raise BrokerReadError("CLIENT_ORDER_ID_REJECTED")
```

`_lane2_id` requires a `lane2` prefix.

Lane 2 writer identities (`alpaca_paper_lifecycle.identities`):

```
intent_id = _token("intent", identity)      # i + sha256[:20]
writer_client = _token("client", identity)  # c + sha256[:20]
broker_id = broker_client_order_id(identity)  # lane2 + identity
```

Lane 2 producer (`_require_authenticated_observation`):

```
if expected_intent.intent_id != intent.intent_id or expected_broker != broker_client_order_id:
    raise GrantError("BROKER_IDENTITY_CONFLICT")
```

## Failing tests

- `tests/integration/test_lane2a_close_capacity_v5_postgres.py::test_actual_combined_payload_is_rejected_by_lane2_parse`
  raises `CLIENT_ORDER_ID_REJECTED` against certified producer
  `dc776a96eb5ea22fd259819e4d9abd606f89989b` /
  `f79e323cbd9c8ac7a9d41cd3b87fe4830b5f0b0e`.
- `tests/integration/test_lane2a_close_capacity_v5_postgres.py::test_certified_lane2_producer_still_rejects_lane4a_client_ids`
  reproduces the same parse rejection on a synthetic Lane 4A-shaped
  `client_` id.
- `tests/integration/test_lane2a_close_capacity_v5_postgres.py::test_producer_identities_do_not_match_lane4a_admission`
  shows that forging a `lane2` client id is not authenticated evidence.

These rejection tests are blocker evidence. They are not combined
acceptance.

## Synthetic identity examples

Lane 4A, receipt `synth_approval_receipt_01`:

- admission `intent_id`: `intent_3d9b791ae181b9db7afd53a5`
- writer `client_order_id`: `client_8c298405a96f34981688d6a5`

Lane 2, instruction identity `synthinstructionidentity01`:

- writer `intent_id`: `ie510ab62dc5cabd2f062`
- writer `client_order_id`: `cf1a7499957b75e242508`
- broker `client_order_id`: `lane2synthinstructionidentity01`
- Lane 4 storage token: `caef5d2f6cf63f4c39ec6`

The Lane 4A writer client id does not start with `lane2`. The Lane 4A
admission intent id is not the Lane 2 writer intent id.

## Expected invariant

One durable parent identity must survive approval, Lane 4A admission,
broker acknowledgment, authenticated Lane 2 parse, receipt production,
Lane 4 reservation/release, restart, and reconciliation.

Accepted Lane 2 production already separates writer tokens from the
Alpaca `lane2` broker client id. Accepted Lane 4A v6 stores one
`client_order_id` and requires ENTRY fills to reuse that stored value.
No accepted contract authorizes Lane 2A to submit a second broker
identity, rewrite the Lane 4A writer id, or treat a forged `lane2` id as
proof.

## Proposed owners

- Lane 4A owns admission `intent_id` / `client_order_id` generation and
  ENTRY fill identity binding.
- Lane 2 owns `parse_individual_order`, `identities()`, and
  `persist_authenticated_broker_receipts` identity checks.
- Lane 1 owns cross-lane reconciliation if those accepted contracts
  remain incompatible.
- Lane 2A owns consumer wiring only. No Lane 2A-owned correction is
  contract-safe.

## Why Lane 2A did not patch this

Submitting `_client_id()` `lane2` values would accept a second identity
and would still fail Lane 4A ENTRY binding. Rewriting the durable Lane 4A
client id would transform an accepted admission identity. Weakening
`parse_individual_order` would trust caller input. Dual-writing a Lane 2
paper intent would create a second parent identity.

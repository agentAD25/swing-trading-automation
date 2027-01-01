# Lane 1 handoff — Lane 4A v7 identity binding

This packet is specialist evidence. It is not integration approval.

## Identities

- Parent certified v6: `72b0470b7801584492f475ca0b869bf4581ba436` /
  `069dbd521356871752e51069d0089b8397b8d3b8`
- Parent verifier: `52d8425a-9193-4142-ba02-c49d7a84705f` (does not transfer)
- Certified Lane 2 producer: `dc776a96eb5ea22fd259819e4d9abd606f89989b` /
  `f79e323cbd9c8ac7a9d41cd3b87fe4830b5f0b0e`
- Frozen Lane 4 inspected read-only:
  `5719eb27203596de4a026904acdaf847ab4a0768`
- Branch: `cursor/db-lane4a-trade-completion-durability`
- Successor SHA/tree: attested after this commit
- Shared `docs/CURRENT_STATE.md` and `docs/ENGINEERING_JOURNAL.md` records
  were prepended. Lane 1 owns later coordinator reconciliation.

## Contract

- `lane4a.trade_completion.7`
- Identity construction: `lane4a.broker_identity.1`
- Consumer interface: `docs/lane4a/CONSUMER.md`
- Lane 2A identity packet: `docs/lane4a/LANE2A_IDENTITY_BINDING_HANDOFF.md`
- Guarded Alembic chain unchanged (`0001`–`0004`)
- Proposed 0005 remains review-only and needs no new identity column

## Changes relative to `72b0470`

- New admissions persist one restart-stable `lane2…` broker identity
- Distinct PAPER writer token remains on the intent
- Historical `client_<24 hex>` rows stay intact
- ENTRY fills match the stored identity
- v6 lifecycle engineering is preserved

## Remaining integration decisions

1. Independent exact-tree verification of the successor
2. Coordinator reconciliation of shared current-state and journal records
3. Guarded-allowlist change if 0005 is accepted
4. Operator grant before operational migration
5. Lane 2A adapter wiring to contract v7 after Lane 4A integration
6. `OPERATOR_LANE4_NEW_EXPOSURE_ADMISSION_CEILING_OPTION_A` remains unissued
7. In-tree `lane4.close_capacity.2` versus frozen Lane 4 `.5` remains a
   Lane 1 reconcile item. Lane 4 files were not modified.

# Lane 1 handoff — Lane 4A v8 original-instruction identity

This packet is specialist evidence. It is not integration approval.

## Identities

- Parent certified v7: `b1785bfc851c13638013af5d8aac5573b48398d0` /
  `a2afbf4fc17d930f05028082a5253b474e59628d`
- Parent verifier: `82b3c1b9-9617-49af-a465-b3d7ec89b15b` (does not transfer)
- Certified Lane 2 identity producer:
  `535386e7a420d5758b02f67028e8a23ee8b659f0` /
  `4b6f25c602a80eda3b60b7204b828203109da60b`
- Certified Lane 2 parse producer:
  `dc776a96eb5ea22fd259819e4d9abd606f89989b` /
  `f79e323cbd9c8ac7a9d41cd3b87fe4830b5f0b0e`
- Frozen Lane 4 inspected read-only:
  `5719eb27203596de4a026904acdaf847ab4a0768`
- Branch: `cursor/db-lane4a-trade-completion-durability`
- Successor SHA/tree: attested after this commit
- Shared `docs/CURRENT_STATE.md` and `docs/ENGINEERING_JOURNAL.md` records
  were prepended. Lane 1 owns later coordinator reconciliation.

## Contract

- `lane4a.trade_completion.8`
- Identity construction: `lane2.broker_client_order_id.1`
- Consumer interface: `docs/lane4a/CONSUMER.md`
- Lane 2A identity packet: `docs/lane4a/LANE2A_IDENTITY_BINDING_HANDOFF.md`
- Guarded Alembic chain unchanged (`0001`–`0004`)
- Proposed 0005 remains review-only and needs no new identity column

## Changes relative to `b1785bf`

- New admissions mint `lane2` plus the original instruction identity
- Original instruction id and identity are durably reconstructed
- Distinct PAPER writer token remains on the intent
- Historical `client_<24 hex>` and v7 `lane2` plus 32-hex rows stay intact
- ENTRY fills match the stored identity
- v7 lifecycle engineering is preserved

## Remaining integration decisions

1. Independent exact-tree verification of the successor
2. Coordinator reconciliation of shared current-state and journal records
3. Guarded-allowlist change if 0005 is accepted
4. Operator grant before operational migration
5. Lane 2A adapter wiring to contract v8 and original-instruction
   `_producer_order` after Lane 4A integration
6. `OPERATOR_LANE4_NEW_EXPOSURE_ADMISSION_CEILING_OPTION_A` remains unissued
7. In-tree `lane4.close_capacity.2` versus frozen Lane 4 `.5` remains a
   Lane 1 reconcile item. Lane 4 files were not modified.

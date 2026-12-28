# Lane 2A handoff — native OCO evidence and reservation overfill

Consume contract `lane4a.trade_completion.5`. Do not import this runtime
until Lane 1 integrates the certified successor. Do not consume the
historical v4 fixture as the final accounting contract.

Interface change relative to v4: persist `NativeOcoEvidence` through
`persist_native_oco_evidence` before reserving a second full-size OCO leg
and before `persist_coverage_evidence`. Other v4 signatures remain.

## Source identity

- Branch: `cursor/db-lane4a-trade-completion-durability`
- Contract: `docs/lane4a/CONTRACT.md`
- Consumer API: `src/swingtrade/lane4a/consumer.py`
- Mapping: `docs/lane4a/CONSUMER.md`
- Fixture: `tests/fixtures/lane4a/contract_v5.json`
- Predecessor: `db46b61add7ce10d4ba93defef5538335cdcc925` /
  `421181c826295240199438d02c8a6ba14540b0e3`
- Successor SHA/tree: attested after this commit

## Native OCO evidence requirements

Lane 2A normalizes broker OCO identity. Lane 4A stores:

- exact `account_binding`
- `coverage_group`
- two distinct reservation identities
- two distinct client-order identities
- two distinct broker-order identities when known

Two bound broker orders with the same caller-supplied coverage group do not
establish native OCO semantics.

## Individual reservation overfill

If Target A is reserved for 2 and the broker reports cumulative fill 3,
Lane 4A preserves the observed fill, does not accept the reservation
violation, records `RESERVATION_OVERFILL`, and freezes execution.

## Terminal observation and delayed fills

Persist delayed fills after cancellation or during cancel/replace.
Conflicting terminal observations freeze execution. Reconciliation remains
available. `may_resubmit` remains false.

## Required adapter regression cases

- Unverified coverage groups cannot over-reserve
- Native OCO de-duplication requires persisted evidence
- Reservation overfill freezes and preserves the observation
- Delayed fill after cancellation is preserved
- `authorizes_submission=false`
- `may_resubmit=false`

## Operational denial

This interface is not an operational grant. Protected, multi-target, timed,
and conditional SELL exits remain economically unauthorized until a later
Operator decision. `authorizes_submission` remains false.

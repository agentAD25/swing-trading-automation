# ADR-0022 Option A activation successor (not issued)

This packet prepares the later activation descendant. It does not accept
ADR-0022, does not issue
`OPERATOR_LANE4_NEW_EXPOSURE_ADMISSION_CEILING_OPTION_A`, and does not
set `CLOSE_CAPACITY_POLICY_ACCEPTED=True`.

## Current source

- Canonical policy flag: `CLOSE_CAPACITY_POLICY_ACCEPTED = False`
- Close contract: `lane4.close_capacity.6`
- Economics contract: `lane4.execution_economics.2`
- Writer blob: `fd70733ce925f45e12df45fb2daea26f14adff9a`
- Schema: revision `0004_instruction_receipts`
- `authorizes_submission` remains false

Isolated tests may monkeypatch the policy flag. That is not production
activation.

## Required before any Boolean change

1. Independent `INDEPENDENT_EXACT_TREE_PASS` of the provenance successor
   that requires durable child receipts, nested broker observation,
   reservation-to-child binding, and durable terminal release proof.
   Caller-created observation objects without those receipts must fail.
2. Operator acceptance of ADR-0022 Option A.
3. A separately named activation descendant whose only policy change is
   `CLOSE_CAPACITY_POLICY_ACCEPTED=True` for that named SHA/tree.
4. Lane 1 exact integration authorization of that activation SHA/tree.

Do not activate by changing the Boolean alone. Do not treat passing tests
as Operator acceptance.

## Intended accepted behavior (inactive)

PAPER only. Three new-exposure admissions per America/New_York trading
day. Eight per campaign. Verified risk-reducing closes do not consume
those slots. Unverified SELL still counts. No short, no oversell, no
LIVE, no automatic broker POST. Historical admission rows stay unmodified.

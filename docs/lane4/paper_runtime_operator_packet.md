# Operator-only PAPER runtime packet

This packet does not issue a decision. It does not authorize a connection,
migration, grant, credential read, or broker call.

## Current denials

- `OPERATOR_LANE4_DEV_SCHEMA_BOOTSTRAP_AUTHORIZED` is not issued.
- `OPERATOR_LANE4_APP_SYNTHETIC_WRITE_AUTHORIZED` is not issued.
- ADR-0015 remains Proposed. `OPERATOR_DEV_SCHEMA_ENTRY_EXACT_INTEGRATION_AUTHORIZED`
  is not recorded in current state.
- `DATABASE_EXECUTION_EFFECTIVE` stays false.
- `TRUST_ANCHOR_MODULUS` stays None.
- `ORDER_DURABILITY_UNAVAILABLE` remains the production stop.
- Gate C2 flags stay false. `trading_ready` stays false.

The signing-key custody policy is already accepted. Do not provision the
private key from this packet.

## One consolidated Operator action, if Monday runtime is required

Issue one decision that names all of the following, or issue none:

1. Exact source commit and tree of the independently verified candidate.
2. Whether `swingtrade_receipt_dev` must first be bootstrapped to
   `0004_instruction_receipts` under
   `OPERATOR_LANE4_DEV_SCHEMA_BOOTSTRAP_AUTHORIZED`.
3. Whether `swingtrade_app` already holds the reviewed SELECT/INSERT
   matrix on that database. Do not grant `swingtrade_app` on
   `swingtrade_receipt_test`.
4. `OPERATOR_LANE4_APP_SYNTHETIC_WRITE_AUTHORIZED` for one attended
   `swingtrade_app` sitting on `swingtrade_receipt_dev` only.
5. Dedicated service start/stop of `postgresql-swingtrade-16` only.
   Leave `postgresql-x64-16` untouched.

Until that decision is effective, the application-role sitting stays
`NOT_RUN`.

The same sitting, when later authorized, must record two independent
PAPER lifecycles on the one application database. It must not create a
second ledger. Persistence readiness is not broker-submission authority
and is not StatsEdge symbol eligibility.

# Operator bootstrap decision packet

- Recorded: 2026-12-19
- Lane: LANE-4
- Status: decision packet only. No decision is issued here.

Do not combine policy approval with execution approval. Do not request
execution authorization before a verifiably safe executable package
exists.

## Decision 1

Name: `OPERATOR_DEV_SCHEMA_ENTRY_EXACT_INTEGRATION_AUTHORIZED`

Status: already issued on 2026-12-12 for commit
`f792ab5696ebdc58b34aec01f1b5409358759990` and tree
`56abab611daa2deae4ee29946e1a73f75b808661`. Independent verifier
`9b4ba144-263d-4500-8762-82406d2c96cb` returned
`INDEPENDENT_EXACT_TREE_PASS`. The commit remains an ancestor of
canonical main. Do not reissue Decision 1.

Lane 1 may later record that historical decision in current state.
That recording is not a new Operator approval.

## Decision 2

Name: `OPERATOR_LANE4_DEV_SCHEMA_ONE_TIME_BOOTSTRAP_POLICY_ACCEPTED`

This accepts Approach B as a separately governed one-time mechanism.
It does not authorize the database sitting.

Required Operator language:

```
I am the human Operator.

I issue:

OPERATOR_LANE4_DEV_SCHEMA_ONE_TIME_BOOTSTRAP_POLICY_ACCEPTED

I accept Approach B as a separately governed, attended, one-time
bootstrap of 127.0.0.1:5433/swingtrade_receipt_dev, system identifier
7707684291752896980, executor swingtrade_migrator, revision ceiling
0004_instruction_receipts.

The accepted security contract is
docs/lane4/approach_b_one_time_bootstrap_design.md.

Approach A remains preserved. STAGE_E_CERTIFIED stays False.
DATABASE_EXECUTION_EFFECTIVE stays False.
execution_attestation_problem() stays fail-closed.

This decision authorizes later offline implementation of the five
ADR-0015 paths plus directly associated tests. It does not authorize
starting PostgreSQL, connecting, migrating, granting, revoking,
synthetic writes, or broker orders.
```

## Decision 3, later

Actual database bootstrap authorization. Issue only after:

- Decisions 1 and 2 are recorded effective
- Approach B source is implemented and independently verified
- a PostgreSQL public modulus is pinned
- the Operator-held private key has signed an exact-source authorization

This packet does not supply Decision 3 language for immediate use.

## Decision 4, later

`OPERATOR_LANE4_APP_SYNTHETIC_WRITE_AUTHORIZED`

Issue only after schema installation and application grants are
independently verified, and only for the exact certified application
harness commit, `swingtrade_receipt_dev`, and `swingtrade_app`.

## Next Operator action

Issue Decision 2. Do not reissue Decision 1. Do not authorize
execution yet.

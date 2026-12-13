# PAPER execution-mode contract proposal

- Recorded: 2026-12-13
- Semantics: accepted by Operator decision `OPERATOR_LANE4_PAPER_MODE_CONTRACT_SEMANTICS_AUTHORIZED`
- Source: the enum member and the `PostgresIntentRepository.create_or_get` guard are applied together on draft PR #153
- Canonical integration: not done. This file is not a merge approval
- Owner of canonical integration: Lane 1

## Accepted semantics

The Operator accepted these semantics. The shared edit on this branch is limited to the enum member and the repository guard:

A. `PAPER` is a separate execution-intent classification.
B. `PAPER` is never stored as `DRY_RUN`.
C. The provider environment token is `alpaca_paper`.
D. The environment token `paper` stays rejected.
E. DRY_RUN writers accept `ExecutionMode.DRY_RUN` only.
F. The PAPER writer accepts `PaperIntent` only until a later accepted adapter exists.
G. A PAPER persistence record does not authorize order submission. `authorizes_submission` stays false.
H. `LIVE`, `LIVE_SHADOW`, and `SIM` keep their current rejection rules.
I. Existing DRY_RUN rows and their idempotency digests stay unchanged.
J. No submit, cancel, or replace path is enabled.
K. Adding the enum member must not make `PostgresIntentRepository.create_or_get` or any generic writer persist that member.

## Current consumer audit

Every production `ExecutionMode` use on this branch compares against `DRY_RUN` or copies `mode.value`.

| Module | Current behavior | Required guard if `PAPER` is added |
| --- | --- | --- |
| `domain.ExecutionMode` | `DRY_RUN`, `SIM`, `LIVE_SHADOW`, `LIVE`, `PAPER` on this branch. Canonical main still has the first four | Do not add another member in this change |
| `persistence.canonical_economic_intent` | Copies `intent.mode.value` into the digest | A PAPER value changes the digest. DRY_RUN digests stay stable because their mode string does not change |
| `persistence.PostgresIntentRepository.create_or_get` | Rejects every mode other than `DRY_RUN` before SQL on this branch | Keep that rejection in the same commit as `ExecutionMode.PAPER` |
| `execution_ledger.record_dry_run_intent` | Rejects a mode other than `DRY_RUN` before SQL | Keep that rejection |
| `execution_ledger_correlation` | Requires `DRY_RUN` | Keep that rejection |
| `execution_ledger_paper` | Rejects `OrderIntent`. Stores mode `PAPER` | Keep that separation |
| `safety.authorize_dispatch` | Denies a mode other than `DRY_RUN` | Keep that denial |
| `broker.Broker.submit` | Refuses a mode other than `DRY_RUN` before the repository call | Keep that refusal |
| `config.RuntimeConfig` | Refuses a mode other than `DRY_RUN` | Keep that refusal |
| `alpaca_paper_order_plan` | Builds and accepts `DRY_RUN` only | Lane 2. Do not treat `PAPER` as eligible |
| `alpaca_paper_order_sim` | Requires `DRY_RUN` | Lane 2. Unchanged |
| `alpaca_paper_correlation_consumer` | Requires `DRY_RUN` | Lane 2. Unchanged |
| `alpaca_paper_attempt` | Requires `DRY_RUN` | Lane 2. Unchanged |

`PostgresIntentRepository.create_or_get` rejects every mode other than `DRY_RUN` before SQL, in the same commit that adds `ExecutionMode.PAPER`. That commit is not on canonical main.

## Counter read

Tick rows use idempotency operation `paper_tick` and scope the campaign id. `paper_counters` reads `idempotency_records.key` with a lower and upper bound on that campaign prefix. The primary key supports that range. No new index and no migration are proposed. The count meaning is unchanged: one admission, attempt, submission, or fill tick per intent.

Open-order count and notional exposure stay blocked. No accepted policy supplies those fields.

## Campaign and account bindings

`campaign_binding` and `account_binding` are 64-hex values supplied by Lane 2. Lane 4 stores them and rejects a conflicting identity. Lane 4 does not verify the issuer.

## Acceptance checkpoint

The enum member and the repository guard are together on this branch. Lane 1 has not integrated that commit onto canonical main. Until that integration, canonical `ExecutionMode` has no `PAPER` member.

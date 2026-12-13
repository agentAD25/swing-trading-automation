# PAPER execution-mode contract proposal

- Recorded: 2026-12-13
- Status: PROPOSED. Not accepted. Not applied to `src/swingtrade/domain.py`.
- Owner of acceptance: Lane 1
- Source candidate that this proposal accompanies: draft PR #153

This file is the exact shared-contract package. It does not add `ExecutionMode.PAPER`. It does not authorize a database write, a broker request, or a merge.

## Decision requested

Accept these semantics, and only then edit the shared modules named below:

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
| `domain.ExecutionMode` | `DRY_RUN`, `SIM`, `LIVE_SHADOW`, `LIVE` | Add `PAPER = "PAPER"` only in the accepted change |
| `persistence.canonical_economic_intent` | Copies `intent.mode.value` into the digest | A PAPER value changes the digest. DRY_RUN digests stay stable because their mode string does not change |
| `persistence.PostgresIntentRepository.create_or_get` | Writes any `OrderIntent` and a DRY_RUN observation. It does not check the mode | Reject every mode other than `DRY_RUN` before SQL |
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

`PostgresIntentRepository.create_or_get` is the path that would silently accept a new enum member. The accepted change must close it in the same commit as the enum. Lane 4 has not edited `domain.py` or `persistence.py`.

## Counter read

Tick rows use idempotency operation `paper_tick` and scope the campaign id. `paper_counters` reads `idempotency_records.key` with a lower and upper bound on that campaign prefix. The primary key supports that range. No new index and no migration are proposed. The count meaning is unchanged: one admission, attempt, submission, or fill tick per intent.

Open-order count and notional exposure stay blocked. No accepted policy supplies those fields.

## Campaign and account bindings

`campaign_binding` and `account_binding` are 64-hex values supplied by Lane 2. Lane 4 stores them and rejects a conflicting identity. Lane 4 does not verify the issuer.

## Acceptance checkpoint

Lane 1 acceptance has to name this file's semantics and the exact commit that applies the enum and the `PostgresIntentRepository` guard together. Until that commit exists, `ExecutionMode` has no `PAPER` member.

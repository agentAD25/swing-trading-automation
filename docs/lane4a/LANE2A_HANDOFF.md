# Lane 2A handoff — durable approved instruction

Lane 2A does not need to import PR #185. Consume contract
`lane4a.trade_completion.2` and `tests/fixtures/lane4a/contract_v2.json`.
Historical v1 fixtures remain for audit only.

## Source identity

- Branch: `cursor/db-lane4a-trade-completion-durability`
- Contract: `docs/lane4a/CONTRACT.md`
- Store: `src/swingtrade/lane4a/handoff.py`, `admission.py`, `broker.py`
- Fixtures: `tests/fixtures/lane4a/contract_v2.json`
- Successor SHA/tree: attested after this commit

## Instruction representation

Schema `lane3a.completion.1` fields are stored on
`lane4a_economics_revisions.canonical_economics`. Entry-only AAPL BUY 1 LIMIT
DAY may omit stop and targets. Present stop, targets, or time rules are
preserved and are not defaulted.

## Approval and admission

- Approval accepted is not admission.
- Admission calls `record_paper_intent` with ceilings 3 and 8.
- `authorizes_submission` stays false.
- Caller `OperationalGrant` values are unverified bindings, not an
  operational grant.
- Missing bindings, expired approval, revoked approval, changed economics,
  mismatched campaign or account, and LIVE host fail closed.
- Required protection yields `PROTECTION_UNSUPPORTED` and is not admitted as
  an unprotected entry.

## Outbox lease

1. Read admitted `lane4a_execution_handoffs`.
2. `claim_handoff` takes `FOR UPDATE` and a lease of 1–300 seconds.
3. Replay of the same unexpired owner returns the same generation.
4. An expired unsubmitted CLAIMED lease may be reclaimed with a new
   generation. The previous generation is stale.
5. `note_submission` requires owner, generation, and unexpired lease. It is
   the durable submission marker and is not broker acknowledgment.
6. `UNKNOWN`, `SUBMISSION_NOTED`, acknowledged, filled, and terminal states
   are reconciliation-only. Do not submit a second order automatically.
7. `consume_handoff` derives the approval request from the receipt. A
   supplied request identity must match.

## UNKNOWN and reconciliation

`recover_handoff` returns durable state with `may_resubmit=false`.
Reconciliation may record broker observations after uncertainty. It does not
grant resubmission authority.

## Unsupported protection

If stop, targets, multiple targets, expiration, or conditional exit are
required, persist the economics and refuse execution. Do not drop protection
to fit the current entry envelope.

## Retired v1 behavior

Do not reclaim UNKNOWN. Do not trust a caller approval-request identity
without receipt binding. Do not ignore lease generation. Do not treat
protected instructions as ELIGIBLE.

## Required consumer regressions

- UNKNOWN reclaim refused
- stale generation refused
- cross-request consume refused
- submission marker required before acknowledgment persistence
- protected instruction non-executable
- ceilings 3 and 8 unchanged
- `authorizes_submission=false`

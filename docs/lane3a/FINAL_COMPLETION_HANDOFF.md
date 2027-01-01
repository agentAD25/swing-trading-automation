# Lane 3A final incomplete-trade completion handoff

Status: specialist publication. Not integration approval. Not operational
activation. Not actual Gmail proof.

## Parent

Canonical parent: `05a40c4e769464d89ac2b4b21f2641ec38328045` /
`509ee0ac6a40bec47c058cd01ebf5019baa84afb`.

Certified incomplete-trade baseline: `f20faf9afd297e2e234968d57d07073cac5b2929` /
`41d90a24633d160097dab6e2d6b7ebf2d938e3b6`.

Lane 3 parser `signal_candidate.py` blob remains
`6d80666987d1a8f589ea018efc079b7257f92a96`.

## Classification requested of Lane 1

`LANE3A_OWNED_ENGINEERING_CERTIFIED_DOWNSTREAM_CONVERGENCE_PENDING`

`LANE3A_FINAL_COMPLETION_CONTRACT_INTEGRATION_CERTIFIED` is not claimed.
Actual scheduled `poll-once` still delivers acquired messages only to the
research store. Canonical Lane 4A remains `lane4a.trade_completion.5`.
Lane 2A production consume remains fail-closed for protective exits.

## Scheduled acquisition

Public entrypoint: `python -m swingtrade.gmail_local_connect poll-once`.

Call chain today:

1. `run_local_windows_readonly_poll`
2. Gmail readonly acquisition
3. MIME parse, provenance, sender authentication, Lane 3 parser
4. `AcquiredMessage` discards the MIME body
5. `_research` calls `research_store.deliver` only
6. `_remember_completed` then checkpoints

Lane 3A adapter: `swingtrade.lane3a.scheduled_intake.retain_scheduled_acquired`.
Accepted extension point: `on_research`, which runs before checkpoint.

Required Lane 3 change, not made here:

```
# After MIME parse, before discarding the body:
retain_scheduled_acquired(
    acquired,
    lane3a_context,
    sender=lane3a_sender,
    raw_mime=same_run_mime,
    engine=disposable_or_authorized_engine,
)
```

Without that MIME, a December 28 USO preview cannot be recovered from
`AcquiredMessage` alone. Isolated tests prove that `run_readonly_connection`
retains an incomplete USO idea before checkpoint when MIME is supplied, and
that a retention exception prevents checkpoint advancement. Production
`poll-once` and the scheduler were not modified.

## Conditional economics

Lane 3A collects typed Operator fields for last/stop/stop-limit triggers,
session-close stops as unresolved `CLOSE`, holding periods, close-by
date/time, supported conditions, target quantities, and entry expiration.
Unsupported indicators and arbitrary expressions fail closed. Holding
periods start from the authenticated source receipt, not `VALID_UNTIL`.
Calendar-day closes that land on a weekend or holiday roll to the next
America/New_York trading session.

## Operator reply

Ordinary Gmail Reply quoted history after an authored `KEY=VALUE` block is
ignored. Quoted history is never an approval source. Quote-before-authored
replies remain `AMBIGUOUS_REPLY_BOUNDARY`. Commissioning REJECT remains the
unquoted packet format.

## Downstream

In-tree Lane 4A `admit_handoff` returns `PROTECTION_UNSUPPORTED` for
protected instructions. Isolated overlay against independently certified
Lane 4A v7 `b1785bfc851c13638013af5d8aac5573b48398d0` /
`a2afbf4fc17d930f05028082a5253b474e59628d` admitted a completed AAPL
instruction and bound Lane 2A structure. Overlay evidence is not canonical
integration. Uncertified Lane 2A `6818a3220c3e95db689286bd23372f2aaff08fcc`
was not consumed.

USO remains outside AAPL-only economic authority. Historical values
`136.02`, `75.59`, `80.93`, and `44` trading days are not executable.
Actual December 28 mailbox acquisition remains `NOT_VERIFIED`.

## Safety

`TRADE_COMPLETION_EMAIL_WORKFLOW_ENABLED=False`.
Broker authorization remains false. `LIVE` remains denied.
No Gmail poll, OAuth consent, credential enrollment, operational
PostgreSQL mutation, commissioning send, or broker order.

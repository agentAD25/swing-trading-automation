# Application-role certification sitting

- Recorded: 2026-12-19
- Status: prepared. Not authorized. `NOT_RUN`

This sitting is after a verified Approach B bootstrap. It uses the
PR #157 PAPER writer at commit
`9708acde9824343bbc823d28dc12fe40854e49d6`.

Required later Operator decision:

`OPERATOR_LANE4_APP_SYNTHETIC_WRITE_AUTHORIZED`

No broker submission is part of this certification.

The two-lifecycle harness must prove committed records, fresh-connection
durability, two independent economic identities, distinct
`client_order_id` values, idempotent replay, exclusive attempt
ownership, independent observations, `UNKNOWN` handling, partial and
full fills, shared applicable risk counters, account and campaign
isolation, restart recovery, least privilege, denial of destructive
operations, and preservation of unrelated rows.

The sitting must use the accepted writer capabilities on that commit:

- `recover_paper_lifecycle` returns `PaperLifecycle` and `restart_class`
- `REJECTED` is a stored terminal outcome
- cumulative `FILL` quantities may increase and must not decrease
- broker observation fields are optional and validated

Lane 2 broker `lane2...` ids are not PAPER `client_order_id` values.

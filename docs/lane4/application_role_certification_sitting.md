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

Current writer limits that the sitting must not paper over:

- `REJECTED` is not a stored PAPER outcome
- a later `FILL` with a different quantity conflicts
- `recover_paper_lifecycle` is not a writer function; recovery is
  `confirm_paper_intent` on a fresh connection

Lane 2 broker `lane2...` ids are not PAPER `client_order_id` values.

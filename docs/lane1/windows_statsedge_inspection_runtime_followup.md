# Windows StatsEdge inspection runtime follow-up

- Date: 2026-12-20
- Status: prepared. Not executed.
- Not a full application deployment. Not a Gmail poll. Not credential access.

## Distinguished states

| State | After this coordinator sitting |
| --- | --- |
| GitHub `main` | `8257bda5` (PR #165). Activation JSON still inert until PR #166 grant. |
| Local `origin/main` | Requires a later attended `git fetch origin` after the PR #166 SHA is on GitHub `main`. |
| Deployed HEAD `D:\swing-trading-automation` | Reported `29bc355`. Contains the certified activation evaluator and eligibility blob `ef233f36` matching source S. |
| Public record visible to runtime | Runtime reads `origin/main:docs/connectivity/gmail-statsedge-inspection-activation.json`. Not visible as AUTHORIZED until that object is on fetched `origin/main`. |
| Actual inspection enabled | False until the authorized JSON is on fetched `origin/main`, S is an ancestor, window valid, and an armed poll runs. |
| Scheduled Gmail polling successful | Not evidenced here. Do not poll. |

## Smallest later attended operation

After `LANE1_PR166_POST165_RECONCILED_EXACT_INTEGRATION_AUTHORIZED` lands
the named SHA on GitHub `main`:

1. Attended `git fetch origin` in the protected checkout so local
   `origin/main` sees the AUTHORIZED eight-key JSON.
2. Do not reset checkpoints, HMAC, budgets, or spent markers.
3. Do not change the scheduler.
4. Do not access credentials.
5. Do not full-redeploy merely to change the public inspection record
   when HEAD already contains the evaluator and matching eligibility blob.

A fetch is not inspection success and is not economic admission.

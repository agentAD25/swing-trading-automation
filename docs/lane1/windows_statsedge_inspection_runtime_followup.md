# Windows StatsEdge inspection runtime follow-up

- Date: 2026-12-20
- Status: prepared. Not executed by Lane 1.
- Owner: Lane 3 attended Git-reference synchronization
- Not a full application deployment. Not a Gmail poll. Not credential access.

## Distinguished states after PR #166 exact integration

| State | After `12ab577` on GitHub `main` |
| --- | --- |
| GitHub `main` | `12ab577745f92d542586612555fb702b4268ff99` / `1a5c01bf`. Activation JSON is `OPERATOR_LANE3_STATSEDGE_INSPECTION_ACTIVATION_AUTHORIZED`. |
| Local `origin/main` | Requires attended `git fetch origin` in the protected checkout. |
| Deployed HEAD `D:\swing-trading-automation` | Reported `29bc355`. Contains the certified activation evaluator. Eligibility blob `ef233f36` matches source S and canonical `12ab577`. Full redeploy is not required merely to consume the public record. |
| Public record visible to runtime | Runtime reads `origin/main:docs/connectivity/gmail-statsedge-inspection-activation.json`. Not visible as AUTHORIZED until local `origin/main` is fetched. |
| Actual inspection enabled | False until fetched `origin/main` has the AUTHORIZED JSON, S is an ancestor of that `origin/main`, window valid, `revoked=false`, HEAD eligibility blob equals S, and an armed poll runs. |
| Scheduled Gmail polling successful | Not evidenced here. Do not poll. |

Canonical-source authorization effectiveness and actual Gmail polling
success are different evidence classes.

## Smallest Lane 3 attended operation

1. Attended `git fetch origin` in `D:\swing-trading-automation` so local
   `origin/main` is `12ab577`.
2. Do not reset checkpoints, HMAC, budgets, or spent markers.
3. Do not change the scheduler.
4. Do not access credentials.
5. Do not full-redeploy merely to change the public inspection record
   when HEAD already contains the evaluator and matching eligibility blob.

A fetch is not inspection success, not economic admission, and not PAPER.
Lane 1 did not perform this operation.

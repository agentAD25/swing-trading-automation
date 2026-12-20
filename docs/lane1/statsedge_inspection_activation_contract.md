# Non-executable StatsEdge inspection activation contract

- Status: Coordinator contract, not yet Operator-accepted
- Date: 2026-12-20
- Owner of implementation: Lane 3
- Certified source S: `1b6dffbd2dca90369c3db5b50ebd752ef4db869a`
  tree `b57aa1ca432b5c569f31504a03b3bc0739bf99a9`
  verifier `bc-ea7a1231-b8ed-42b7-9981-73d3e8699a0a`
  Gmail pilot blob `4a193800011f69a96f943a51f75b4627fe8a443a`
- Authorization descendant A: `3338c639571af828b62974bd4769a5364022c85e`
  tree `9f10024aca81fd352202d54581da837d4dc1689f`
  public JSON blob `5010ea6d5269c234c2e83efc0e920c7a9e352321`
- Independent verification of A is not claimed by Lane 3

## Binding after PR #144 reconciliation

Local history-preserving merge
`c099909ab6dd4e72f6614c715e72ead48037108b`,
tree `17963aff53782ca09f32bfa20abffa4d02df2892`,
parents `3338c639` and `b126e115`.

S remains an ancestor. HEAD pilot blob equals S. Public JSON still
names S. `_require_live_anchor()` continues to load
`origin/main:docs/connectivity/gmail-standing-authorization.json` and
requires S to be an ancestor of `origin/main`. A new authorization
descendant is not required if the pilot blob stays `4a193800`.

This merge is not independently certified and is not canonical `main`.

## Activation gap

`production_forward_intake_enabled()` returns `False`. Integrating S+A
does not inspect newly acquired StatsEdge mail. Standing
`gmail.readonly` is not this feature grant.

ADR-0016 remains Proposed. Option A becomes the inspection rule only
when independent PASS, `OPERATOR_ADR0016_SIGNAL_ELIGIBILITY_OPTION_A_ACCEPTED`,
and canonical ancestry are all true for the named commit.

## Required activation source, Lane 3 only

Do not edit `gmail_readonly_pilot.py` or the standing JSON. That would
break Dual S+A and force another authorization descendant.

Change only:

- `src/swingtrade/group4_email/signal_eligibility.py`
- `tests/group4_email/test_signal_eligibility.py`
- `tests/group4_email/test_research_delivery.py`
- one new public record
  `docs/connectivity/gmail-statsedge-inspection-activation.json`

The public record is loaded from `origin/main` only, same pattern as
the standing grant. Required keys:

- `decision` =
  `OPERATOR_LANE3_STATSEDGE_INSPECTION_ACTIVATION_AUTHORIZED`
- `integrated_commit` / `integrated_tree` of the activation source
- `verifier`
- `revoked`
- `not_before` / `expires_at`
- `scope` = same-run acquired-message inspection only

`production_forward_intake_enabled()` returns true only when that
`origin/main` record is unrevoked, in window, names a commit that is an
ancestor of `origin/main`, and `HEAD:signal_eligibility.py` equals that
commit's blob. Environment variables, caller booleans, unsigned local
files, and clock/identity overrides are rejected.

Until the grant is effective, the function stays false.

## Required offline proof

Injected transports only:

- Disabled default unchanged on S+A.
- Authorized inspection reports only privacy-safe fields.
- Replayed and checkpointed messages are not new instructions.
- Poll-context cleanup on success and error.
- Reporting failures do not cause economic activity.
- No extra Gmail GET.
- No OAuth scope change.
- No research-store or checkpoint mutation from inspection.
- No broker transport or database economic call.
- Activation revocation fails closed.
- Runtime can restore certified S+A.

## Runtime protection

Do not deploy onto `D:\swing-trading-automation`.
Previously certified runtime `80cd2dab318e1673e45f39fe304d01dd1d2f40ef`.
Do not change `swing-trading-lane3-gmail-poll` until the exact
activation SHA is independently verified, integrated, granted, and a
later Windows deployment decision names it.

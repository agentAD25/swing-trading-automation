# Non-executable StatsEdge inspection activation contract

- Status: Coordinator contract. Source-path grant is already issued.
  Effective inspection activation is not issued.
- Date: 2026-12-20
- Owner of implementation: Lane 3
- Certified source S: `1b6dffbd2dca90369c3db5b50ebd752ef4db869a`
  tree `b57aa1ca432b5c569f31504a03b3bc0739bf99a9`
  verifier `bc-ea7a1231-b8ed-42b7-9981-73d3e8699a0a`
  Gmail pilot blob `4a193800011f69a96f943a51f75b4627fe8a443a`
- Public JSON blob `5010ea6d5269c234c2e83efc0e920c7a9e352321`
- Independently verified S+A merge
  `c099909ab6dd4e72f6614c715e72ead48037108b` is an ancestor of
  canonical `main`

## Binding on canonical main

ADR-0016 Option A is Accepted as the inspection-label rule.
`production_forward_intake_enabled()` stays False.
`OPERATOR_LANE3_STATSEDGE_INSPECTION_ACTIVATION_SOURCE_AUTHORIZED` is
already effective for four paths only:

- `src/swingtrade/group4_email/signal_eligibility.py`
- `tests/group4_email/test_signal_eligibility.py`
- `tests/group4_email/test_research_delivery.py`
- `docs/connectivity/gmail-statsedge-inspection-activation.json`

Do not edit `gmail_readonly_pilot.py` or
`docs/connectivity/gmail-standing-authorization.json`.

Do not request the source-path grant again.

## Activation gap

The later decision
`OPERATOR_LANE3_STATSEDGE_INSPECTION_ACTIVATION_AUTHORIZED` remains
unissued. It may name only an exact independently verified activation
SHA/tree after that SHA is an ancestor of canonical `main`.

The public record is loaded from `origin/main` only.
`production_forward_intake_enabled()` returns true only when that
record is unrevoked, in window, names a commit that is an ancestor of
`origin/main`, and `HEAD:signal_eligibility.py` equals that commit's
blob.

## Production checkout mismatch

Protected Windows checkout `D:\swing-trading-automation` remains
`80cd2dab318e1673e45f39fe304d01dd1d2f40ef`, pilot `71ba1a3`. Canonical
JSON requires HEAD pilot `4a193800`. Restore parity by a later
attended deploy of current `main`. Decision C is not that deploy.
Do not disable `_require_live_anchor()`. Do not change
`swing-trading-lane3-gmail-poll`.

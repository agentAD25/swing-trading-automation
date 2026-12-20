# PAPER two-order isolation evidence

This is Lane 4 evidence for the two-order Monday PAPER acceptance
amendment. It is not broker submission authority, not StatsEdge symbol
eligibility, and not application-role certification.

The accepted writer records both acceptance tracks on the same
revision-0004 tables. There is no second database and no StatsEdge
ledger.

## What the offline suite proves

- Direct AAPL admission and a second independent PAPER admission produce
  distinct economic digests and client-order identities.
- Replay of either instruction is idempotent and does not increment
  counters.
- A fill on the first lifecycle does not change the second lifecycle.
- An UNKNOWN outcome on the second lifecycle does not change the first
  fill.
- `paper_counters` stays bounded to the requested campaign, session, and
  daily-risk identity.
- A reused `client_order_id` in the same account namespace conflicts and
  does not admit the second test.
- Sequential admissions that share one campaign accumulate counters
  without reusing identity.
- Recovery reads committed state per intent. A digest from one lifecycle
  cannot confirm or recover the other.

The second-lifecycle fixture uses symbol `TESTB` and a synthetic
fingerprint. That fixture is persistence isolation only. It is not an
authenticated StatsEdge instruction and it is not campaign eligibility.

## What remains unauthorized

Real PostgreSQL application-role verification stays `NOT_RUN` until
`OPERATOR_LANE4_APP_SYNTHETIC_WRITE_AUTHORIZED` names the exact candidate
and the `swingtrade_receipt_dev` sitting. `swingtrade_app` stays denied on
`swingtrade_receipt_test`.

No Alpaca order was submitted. `authorizes_submission` stays false.
`ORDER_DURABILITY_UNAVAILABLE` remains the production stop.

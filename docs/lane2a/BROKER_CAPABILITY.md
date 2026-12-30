# Lane 2A broker capability notes

Sources, accessed 2026-12-30:

- Placing Orders, Alpaca, https://docs.alpaca.markets/docs/orders-at-alpaca
- Create an Order, Alpaca, https://docs.alpaca.markets/reference/postorder

These notes are documentation evidence, not operational PAPER proof.
Synthetic responses in Lane 2A tests are not broker acceptance.
No provider call was made for this matrix.

## Premarket provider capability matrix

| Question | First-party evidence | Lane 2A behavior |
|---|---|---|
| Equity order classes | `simple`, `oco`, `oto`, `bracket` | Serializer supports those classes only after admitted economics |
| Bracket / OCO / OTO TIF | `day` or `gtc` | Other TIF fails closed |
| Extended-hours execution | Only `limit` with TIF `day` or `gtc` and `extended_hours=true`. Bracket extended hours unsupported | Protected classes refuse `EXTENDED_HOURS_PROTECTION_UNSUPPORTED` when the session is closed |
| Submission after the close | DAY orders not eligible for extended hours and submitted after 4:00pm ET are queued for the next trading day | Documented after-close queue is distinct from pre-open submission |
| Submission before the regular open | DAY orders are eligible during regular hours by default. The fetched pages do not separately confirm pre-open queued acceptance of simple LIMIT DAY | Existing engineering path may stage a simple queued entry; that path is not provider confirmation |
| Broker acceptance | HTTP success or `accepted` is not a fill | Acknowledgment is persisted without treating it as a fill |
| Active protective coverage | Bracket/OTO children activate only after complete parent fill. Nested OCO reports take-profit as parent and stop-loss as child | Queued entry is not active protection. Coverage requires nested broker identities |
| Premarket fill | No synthetic premarket fill is authorized | `PREMARKET_FILL_UNCONFIRMED` |

Extended-hours execution restrictions do not by themselves prove or
disprove the separate queued-submission rule. Where pre-open queued
submission remains unverified, Lane 2 must confirm it before production
use. Lane 2A does not perform real provider calls.

## Nested OCO representation

When orders are retrieved with `nested=true`, Alpaca reports the
take-profit order as the parent and the stop-loss order as a child in
`legs`. Lane 2A normalizes that representation before requiring distinct
broker identities.

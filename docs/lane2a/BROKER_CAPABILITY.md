# Lane 2A broker capability notes

Sources, accessed 2026-12-24:

- Placing Orders, Alpaca, https://docs.alpaca.markets/docs/orders-at-alpaca
- Create an Order, Alpaca, https://docs.alpaca.markets/reference/postorder

Supported claims:

- Equity `order_class` values include `simple`, `oco`, `oto`, and `bracket`.
- A bracket is an entry plus one take-profit and one stop. Children activate
  after the parent is completely filled. TIF must be `day` or `gtc`.
  Extended hours are not supported.
- OCO is an exit pair after a position exists.
- OTO is an entry plus one protective child.
- Native brackets do not express multiple profit targets.
- Extended hours are unsupported for bracket, OTO, and OCO.
- A queued premarket simple LIMIT DAY order is not active protection.
- Crypto supports only `simple`. This campaign is equity AAPL.

These notes are documentation evidence, not operational PAPER proof.
Synthetic responses in Lane 2A tests are not broker acceptance.

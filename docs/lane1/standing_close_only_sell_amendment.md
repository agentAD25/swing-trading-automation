# Standing close-only SELL amendment

- Status: Proposed standing-policy amendment. Not a new ADR.
- Authority already in force: ADR-0012 Option A "sells only to close a
  confirmed campaign-created position".
- Gap: installed standing `directions` is `BUY` only. Production
  `_require_terms` rejects non-BUY with `SHORT_SALE_DENIED`. Current
  AAPL long of 1 therefore blocks the next BUY until a bounded close
  path exists.
- Lane 2 owns the executable close lifecycle. This file is the
  coordinator policy envelope only.

## Recommended initial policy

1. First closing-order **acceptance** is attended and explicitly
   authorized (`OPERATOR_LANE2_ATTENDED_CLOSE_ONLY_SELL_AUTHORIZED`).
2. Unattended closing orders remain denied until
   `OPERATOR_LANE2_UNATTENDED_CLOSE_ONLY_SELL_AUTHORIZED` after the
   complete close lifecycle and applicable authority are independently
   verified on the named successor.
3. No short selling.
4. No unrestricted liquidation.
5. No sale beyond verified available long position.
6. Preserve instrument AAPL, quantity 1, max position 1, max open 1,
   max notional 500, daily 3, campaign 8, LIMIT DAY, PAPER host,
   `live=DENIED`.

## Standing record change (after A2 token)

Add `SELL` to `directions` with close-only semantics. Do not add a
second instrument, raise ceilings, or enable LIVE. Do not treat
ProgramData `adr_0017 Option A accepted` as this amendment.

Installed `authorization.json` is loaded by
`alpaca_paper_standing_authorization.py`. The loader requires the
existing key set, including `directions`, and does **not** read
`close_only_sell`, `allow_short`, `max_sell_qty`, or
`unattended_sell`. Extra keys would be ignored, not enforced. Do not
rely on unused keys in `authorization.json` as close-only authority.

After the A2 token, the standing record change is therefore:

1. Add `SELL` to `directions` in `authorization.json`.
2. Record the close-only envelope in a sibling decision JSON beside
   `authorization.json`, not inside it:
   - `close_only_sell=true`
   - `allow_short=false`
   - `max_sell_qty` equals verified long, never more than `max_qty`
   - `unattended_sell=false` until E2
3. Lane 2 lifecycle enforcement remains mandatory even if standing
   `directions` contains `SELL`. Standing membership alone is not a
   short-sale grant.

## Lifecycle requirements (Lane 2 implementation, not done here)

- SELL only after durable FILL of a campaign-created long on the same
  account, campaign, and symbol.
- Quantity <= verified broker position and <= durable long quantity.
- Position 0 after a successful close; never negative.
- Replay and restart: unknown broker outcome is
  `UNCERTAIN_EXECUTION_NO_RETRY`; no resubmit.
- Historical Test A remains quarantined and is not closed as Test A.

## Separable future decision

Unattended close is **not** implied by unattended BUY consumption, by
ADR-0017 Option A, or by this amendment's `directions` list. It needs
E2 after independent verification of the close path on the successor.

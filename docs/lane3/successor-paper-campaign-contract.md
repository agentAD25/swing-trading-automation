# Successor PAPER campaign contract (Lane 3 bindings)

The signed campaign `OPERATOR_LANE2_ALPACA_PAPER_VALIDATION_CAMPAIGN_AUTHORIZED`
expires `2026-12-21T21:33:36Z` (16:33:36 ET). Lane 2 owns campaign
identity, signature, and the fourteen-day ceiling in
`src/swingtrade/alpaca_paper_campaign.py` (`MAX_CAMPAIGN_DAYS = 14`).
Re-signing the same identity is not a lawful extension.

Lane 3 does not implement or activate a successor campaign. This record
states the Lane 3-owned bindings a successor must satisfy.

## Required successor properties

- New immutable campaign identity. The current `CAMPAIGN_NAME` constant
  cannot be reused by re-signing.
- Separate explicit Operator authorization. Lane 3 instruction grants
  must name that new identity in `campaign_id`.
- Valid issue, start, and end times. End minus start must not exceed
  fourteen days.
- Coverage of the intended market session, including a premarket expiry
  warning if the window would end before a scheduled poll.
- Signed policy and operational release on the Lane 2 side.
- Durable campaign audit trail owned by Lane 2.
- No overlapping duplicate submission authority with Test A or with an
  unreconciled prior campaign order.
- Expiration and revocation remain fail-closed. Old-campaign receipts
  stay bound to the old identity.

## Lane 3 use

`evaluate_instruction_grant` requires a non-empty `campaign_id`. After a
successor exists, Decision 3 (`OPERATOR_LANE3_STATSEDGE_PAPER_INSTRUCTION_AUTHORIZED`)
must name that successor. A grant naming the expired campaign is denied
once `now >= expires_at`.

Do not silently activate a successor. Do not bypass the fourteen-day
ceiling. Do not treat this document as Lane 2 campaign source.

## Operator token (Lane 2-owned, recorded here for the packet)

`OPERATOR_LANE2_ALPACA_PAPER_VALIDATION_SUCCESSOR_CAMPAIGN_AUTHORIZED`

This token is not issued by Lane 3 and is not effective here.

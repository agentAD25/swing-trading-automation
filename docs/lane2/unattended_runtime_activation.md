# Lane 2 unattended PAPER runtime activation procedure

Status: prepared, not issued.
ADR-0017 remains Proposed.
LIVE remains denied.
Production unattended submission remains closed.

## Required Operator decisions

1. Accept ADR-0017 Option A for one named successor commit and tree.
2. Issue `OPERATOR_LANE2_STANDING_PAPER_RUNTIME_AUTHORIZED` binding:
   - PAPER host `paper-api.alpaca.markets`
   - account identity
   - AAPL only unless a later campaign extension exists
   - BUY, quantity 1, notional 500
   - LIMIT / DAY
   - daily 3, campaign 8, max open 1, max position 1
   - premarket readiness 08:00 ET
   - runtime availability 08:00-17:00 ET
   - regular order entry 09:30-16:00 ET, subject to early close
   - expiration, revocation, and emergency disable
3. Independent exact-tree verification of that successor.
4. Lane 1 exact integration onto canonical `main`.

## One-time enrollment

Run only in an operator-controlled terminal.

1. Enroll `PostgreSQL Application Runtime Password` into current-user DPAPI
   or the named custody target. Do not paste the password into chat.
2. Keep the root signing key operator-controlled.
3. If the original root passphrase is unavailable, complete the separate
   trust-root rotation procedure first.
4. Issue a bounded delegated signer. The runtime must not receive
   unrestricted root signing authority.
5. Confirm premarket readiness returns `READY` with `SUBMIT_CALLS=0`.

## What remains closed

- Unattended production submission
- LIVE
- Credential printing
- Database acceptance repetition unless durability source changes
- Integration that would invalidate Test A recovery baseline
  `cdb9cbc39a823956f5cd57da19c91fc903ff39cb`

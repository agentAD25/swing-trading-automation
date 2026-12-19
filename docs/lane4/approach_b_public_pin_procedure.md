# Approach B public-key pin procedure

- Recorded: 2026-12-19
- Lane: LANE-4
- Status: prepared. Not a pin. Not execution authority.

Production values remain:

- `APPROACH_B_TRUST_ANCHOR_MODULUS = None`
- `APPROACH_B_TRUST_ANCHOR_FINGERPRINT = None`
- `TRUST_ANCHOR_MODULUS = None`
- `STAGE_E_CERTIFIED = False`
- `DATABASE_EXECUTION_EFFECTIVE = False`
- `CAMPAIGN_STATE_PATH = ""`

Do not invent a production modulus or fingerprint. Do not run this pin
before Operator review of the public packet.

## Deterministic pin workflow

After the Operator supplies the reviewed public modulus and fingerprint:

1. Accept only those two public values. Never accept a private key.
2. Recompute the fingerprint with
   `migrations_dev.plan.trust_anchor_fingerprint`.
3. Require `approach_b_pin_assignment(modulus, fingerprint)` to return
   the same pair. That helper binds RSA-3072 or stronger, exponent
   65537, the approved fingerprint, PostgreSQL development-schema
   purpose, and unchanged Approach A deny gates.
4. Refuse the Alpaca modulus and the Alpaca fingerprint
   `82f1929fc0a1d785aadb95b56b0b65698141e82dbd537b10b4d413f909e81a88`.
5. Change only `APPROACH_B_TRUST_ANCHOR_MODULUS` and
   `APPROACH_B_TRUST_ANCHOR_FINGERPRINT` in `migrations_dev/plan.py`.
6. Do not accept a runtime key from an environment variable, caller
   argument, or authorization document.
7. Commit the pin, record the new commit and tree, rerun the focused
   negative tests, and obtain independent exact-tree verification.
8. Publish the verified pin. The pin is not migration authority.

The later Decision 3 signature must name that pin commit and tree.
Do not sign against `66910695921aef53ea0f14b3221d01845817608f` or any
later unpinned implementation commit.

Until the Operator supplies the reviewed public values, stop the actual
pin and leave both Approach B trust-anchor constants unset.

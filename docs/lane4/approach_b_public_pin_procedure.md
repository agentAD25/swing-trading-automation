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

Do not invent a production modulus or fingerprint.

## After Operator approval of the public key

1. Accept only the Operator-reviewed public modulus and fingerprint.
2. Recompute the fingerprint with
   `migrations_dev.plan.trust_anchor_fingerprint`.
3. Refuse the pin unless `approach_b_pin_problem(modulus, fingerprint)`
   returns `None`.
4. That helper requires RSA-3072 or stronger, exponent 65537, a matching
   Approach B fingerprint, Approach A still closed, and refusal of the
   known Alpaca public modulus and Alpaca fingerprint
   `82f1929fc0a1d785aadb95b56b0b65698141e82dbd537b10b4d413f909e81a88`.
   The Alpaca fingerprint uses a different algorithm, so modulus identity
   is the refusal that matters.
5. Change only `APPROACH_B_TRUST_ANCHOR_MODULUS` and
   `APPROACH_B_TRUST_ANCHOR_FINGERPRINT` in `migrations_dev/plan.py`.
6. Do not accept a runtime key from an environment variable, caller
   argument, or authorization document.
7. Commit the pin, record the new commit and tree, rerun the focused
   negative tests, and obtain independent exact-tree verification.
8. Publish the verified pin. Do not treat the pin as migration authority.

Until the Operator supplies the reviewed public values, stop the actual
pin and leave both Approach B trust-anchor constants unset.

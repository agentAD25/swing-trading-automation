# ADR-0018: Lost-key Alpaca PAPER trust-root recovery

- Status: Proposed
- Date: 2026-12-21
- Sole Phase 1 decider: Human Operator
- Scope: Replacement of an unavailable RSA signing root without economic expansion
- Supersedes: None
- Superseded by: None

## Context

The encrypted RSA private signing key remains present and its public modulus
matches the pinned trust root. Two attended unlock attempts returned
`PASSPHRASE_REJECTED` with `SUBMIT_CALLS=0`. Credential custody for the RSA
Signing Key Password is absent. The cryptographic library cannot distinguish
an incorrect password from some other encrypted-key unlock failures.

Existing governance pins one production modulus. Recovery that depends on
the unavailable original password cannot proceed. A replacement root requires
explicit Operator authorization, independent verification, canonical
integration, revocation of superseded authority, and preservation of
historical evidence and campaign accounting.

## Safety impact

`DRY_RUN` remains the offline default. `LIVE` remains denied. This proposal
does not generate a production key, pin a new modulus, publish a campaign, or
submit an order. Historical signatures remain bound to the superseded root.
Daily and campaign counters are not reset. Release-consumption records are
not deleted.

## Options considered

### Option A

Authorize lost-key recovery and trust-root replacement for one named
successor. Generate a replacement operator-controlled root. Pin the new
public identity only in independently verified integrated source. Advance
revocation generation. Re-sign campaign continuation under the replacement
root. Keep Test A economics unchanged.

### Option B

Continue requiring the unavailable original RSA Signing Key Password. This
leaves PAPER signing inoperable.

## Decision

## Consequences

Until this ADR is accepted and the named gates pass, the current pinned
modulus remains the only accepted verification root. Unattended submission
stays closed. Agents must not generate the production replacement key.

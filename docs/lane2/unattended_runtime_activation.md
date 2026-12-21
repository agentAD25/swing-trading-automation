# Lane 2 unattended PAPER runtime activation procedure

Status: prepared, not issued.
ADR-0017 remains Proposed.
ADR-0018 remains Proposed.
LIVE remains denied.
Production unattended submission remains closed.

## Required Operator decision

Issue one consolidated decision:
`OPERATOR_LANE2_LOST_KEY_STANDING_PAPER_SERVICE_AUTHORIZED`

That decision covers lost-key recovery, trust-root replacement, superseded
authority revocation, ADR-0017 standing PAPER authority, bounded delegated
signing, secure credential enrollment, full-market coverage, campaign
continuation of `paper-campaign-1`, preserved Test A economics, Test B
restrictions, and emergency disable.

Separate mandatory gates remain:
independent exact-tree verification, Lane 1 integration, and any required
database-acceptance refresh.

## One-time enrollment

After the consolidated decision is issued and the named successor is
integrated, launch the reviewed source-bound packet once:

`scripts/lane2/LANE2_ONE_TIME_ENROLLMENT.ps1`

The packet asks once for:
- RSA Signing Key Password
- PostgreSQL App Password

It generates a replacement operator-controlled root, attests the new public
fingerprint, enrolls a bounded delegated signer, and stores the PostgreSQL
App Password in current-user DPAPI bound to the enrolling Windows SID.
It does not submit an order. It does not print secrets.

## What remains closed until every gate passes

- Unattended production submission
- LIVE
- Credential printing
- Database reset
- Duplicate broker submission

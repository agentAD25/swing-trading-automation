# Consolidated Operator decision request

Status: prepared, not issued.
LIVE: denied.
This request does not itself authorize key generation, credential enrollment,
campaign publication, or order submission.

## Decision name

`OPERATOR_LANE2_LOST_KEY_STANDING_PAPER_SERVICE_AUTHORIZED`

## The Operator is asked to authorize, for one named successor commit and tree

1. Lost-key recovery because the original RSA Signing Key Password is
   operationally unavailable. Two unlock attempts failed. Custody is absent.
2. Trust-root replacement: generate a new operator-controlled RSA-3072 root,
   attest the new public fingerprint, and pin it only after independent
   verification and Lane 1 integration.
3. Revocation of superseded signing authority fingerprint
   `82f1929fc0a1d785aadb95b56b0b65698141e82dbd537b10b4d413f909e81a88`.
   Advance revocation generation. Preserve historical signed evidence.
4. Accept ADR-0017 Option A standing PAPER runtime authority and ADR-0018
   Option A lost-key recovery.
5. Bounded delegated signing. The runtime does not receive unrestricted root
   signing authority.
6. One-time secure enrollment of PostgreSQL App Password and delegated signer
   custody. Broker targets remain Alpaca PAPER API Key ID and Alpaca PAPER
   API Secret.
7. Full-market coverage: readiness 08:00 ET, runtime 08:00-17:00 ET, order
   entry 09:30-16:00 ET, automatic session renewal, post-market reconciliation.
8. Campaign continuation of `paper-campaign-1` before `2026-12-21T21:33:36Z`.
   Preserve daily and campaign counters. Do not create a replacement campaign
   identity to evade limits.
9. Preserved Test A economics: PAPER, AAPL, BUY, quantity 1, LIMIT 338, DAY,
   maximum notional 500. Fresh broker observations and durable-state
   reconciliation are required before any submission.
10. Test B remains restricted: Lane 3 owns authentic source fitness, economic
    admission, and authenticated handoff publication. `economic_admission_accepted()`
    stays False until a separate economic-admission decision. No fabricated
    StatsEdge instruction.
11. Emergency disable and revocation remain effective.

## Separate mandatory authorizations

- Lane 1 exact integration of the independently verified successor.
- Independent exact-tree verification of that successor.
- Fresh database-acceptance receipts if the evidence contract still binds
  commit and tree. Predecessor receipts bind `cdb9cbc` /
  `cf30d66b` and do not transfer to a successor tree.
- Test B economic admission remains a separate Lane 3 / Operator decision.

Accelerated development approval is not economic authority.

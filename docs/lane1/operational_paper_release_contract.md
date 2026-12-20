# Operational PAPER release contract

- Status: Coordinator contract, not Operator-accepted, not operational
  permission
- Date: 2026-12-20
- Policy already accepted: ADR-0012 Option A
- Source interface on PR #156
  `831811655dbedeb3156486cca1ad1664c108ba4d`
- This document does not issue operational release

## What the accepted campaign already covers

`OPERATOR_LANE2_ALPACA_PAPER_VALIDATION_CAMPAIGN_AUTHORIZED` plus
canonical ancestry of `0ce3712c05316c198743592de6fbd38f0c89ba25` make
ADR-0012 Option A the sole named Alpaca PAPER policy. While that
campaign is operationally effective, it already names the permitted
PAPER host, AAPL LIMIT DAY one-share economics, three new orders per
America/New_York day, eight new orders over the campaign, and the
approved GET/POST/PATCH/DELETE set.

A signed campaign bundle, a PostgreSQL insert, or a source merge is
not enough by itself to override an outstanding production execution
denial.

## Lane 2 read-only interface

Exact source function on PR #156:

```python
verify_paper_release_readiness(
    order: ApprovedOrder,
    session: SessionFacts,
    observed: ObservationSet,
    *,
    now: datetime,
    source_commit: str,
    expected_commit: str,
    source_tree: str,
    expected_tree: str,
    operational_release: str = "",
    release_id: str = "",
) -> str
```

This classifier never authorizes a broker POST. A valid fixture
currently returns `RUNTIME_ROLE_UNCERTIFIED`. Any
`operational_release` other than `""` or `"DENIED"` is
`FABRICATED_OPERATIONAL_RELEASE`. A nonempty `release_id` is
`UNTRUSTED_OPERATIONAL_ACTIVATION` or `OPERATIONAL_RELEASE_REPLAYED`.

Reuse the existing campaign public modulus and signed
`campaign.bundle` / `campaign-revocation.bundle`. Do not add a second
signing system.

## Outstanding production denials

These remain independently required:

1. `ORDER_DURABILITY_UNAVAILABLE`
2. `CAMPAIGN_ADMISSION_UNCERTIFIED`
3. Application-role certification on `swingtrade_app` /
   `swingtrade_receipt_dev`
4. Locally verified signed campaign activation and unrevoked state
5. Current attended session inside the two-hour / fourteen-day window
6. Source integrity of the exact integrated SHA/tree
7. Gate C2 flags remain false until a later explicit readiness record
8. `trading_ready=false`
9. LIVE remains unauthorized

## Required runtime binding, in order

| Check | Refusal |
| --- | --- |
| Exact certified integrated source SHA/tree | `SOURCE_INTEGRITY_MISMATCH` |
| Accepted writer identity (`3f416c39` or certified successor) | `WRITER_IDENTITY_MISMATCH` |
| Real database and `swingtrade_app` certification | `RUNTIME_ROLE_UNCERTIFIED` |
| PAPER account identity bound by the campaign | `ACCOUNT_BINDING_REJECTED` |
| Signed campaign present, unrevoked, inside window | `CAMPAIGN_INACTIVE` / `CAMPAIGN_REVOKED` |
| Current attended session and expiry | `SESSION_EXPIRED` |
| Approved instruction and economic identity | `INSTRUCTION_NOT_AUTHORIZED` |
| Exact permitted broker operation `POST https://paper-api.alpaca.markets/v2/orders` | `ROUTE_DENIED` / `LIVE_HOST_DENIED` |
| Quantity 1, LIMIT, DAY, buy limit at most $500, AAPL | `ECONOMIC_BOUNDARY_REJECTED` |
| Atomic daily ceiling 3 and campaign ceiling 8 | `CAMPAIGN_ADMISSION_UNCERTIFIED` or `LedgerConflict` |
| Durable pre-dispatch attempt and submission-state proof | `ORDER_DURABILITY_UNAVAILABLE` |
| Replay / consumed release id | `OPERATIONAL_RELEASE_REPLAYED` |
| Emergency revoke | fail closed, no POST |

Admission, persistence, and signed campaign verification do not set
`authorizes_submission=True` while any row above refuses.

## Later Operator decision

Lane 1 does not issue `OPERATOR_LANE2_PAPER_ORDER_RELEASE_AUTHORIZED`
here. That later decision may name only an exact integrated SHA/tree
after every prerequisite above has independent evidence.

# StatsEdge PAPER economic-admission renewal option

- Status: Proposed Dual S+A option. Not live. Not silently applied.
- Current public JSON: `docs/connectivity/gmail-statsedge-economic-admission.json`
- Current `expires_at=1798077600` (`2026-12-23T21:00:00-05:00`)
- Executable source S remains `70e20d191d0f0abe9a5ad12562fafc2aaee2b63a` /
  `ba43bac2403eae080eb2c6e720e96882b2f33e4c`
- Admission Python blob remains `da95dc08d0d2d5d7074615fda42af6bb25789715`
- Verifier remains `bc-b732869d-f252-42b2-9266-5c7954474135`
- Lane 3 ADR-0017 Option A is already Accepted. Do not accept it again.
- Do not reopen ADR-0018.

This option does not include SELL, close, unattended runtime, or an
instruction-specific grant.

## Why a new Dual S+A is required

The live JSON is AUTHORIZED and unrevoked, but time-bounded. Editing
`expires_at` on canonical main would silently extend the grant. The
established mechanism is Dual S+A: keep S, publish authorization
descendant A that updates only the public JSON, CURRENT_STATE, journal,
and (if needed) ADR Decision text, then independently verify A and
integrate A onto `origin/main`.

Admission is live-effective only when that A is an ancestor of
`origin/main`. A true `economic_admission_effective()` result is not an
order.

## Authority envelope (unchanged)

| Field | Value |
| --- | --- |
| host | `paper-api.alpaca.markets` |
| instrument | AAPL |
| side | BUY |
| quantity | 1 |
| order_type | LIMIT |
| time_in_force | DAY |
| max_notional | 500 |
| scope | `alpaca-paper-one-share-limit-day-buy` |
| revoked | false |
| not_before | `1796681911` |
| integrated_commit / tree | S `70e20d19` / `ba43bac2` |
| LIVE | denied |

SELL, close, and unattended dispatch are outside this envelope.

## Proposed expiration

Must remain inside the signed PAPER campaign and must not exceed
standing campaign end `2027-01-04T16:42:11Z` (`1799080931`).
`2027-01-04T21:00:00-05:00` (`1799114400`) is **after** campaign end
and is rejected.

### Option A (recommended)

`expires_at=1799080931` (`2027-01-04T16:42:11Z`). Aligns with standing
authorization and Dual S+A "not after campaign end".

### Option B (shorter)

`expires_at=1798682400` (`2026-12-30T21:00:00-05:00`). One additional
bounded week. Requires another renewal after that instant.

Operator selects A or B. Lane 1 does not select by editing the live
file.

## Revocation

`revoked=false` until a later Operator revocation JSON. Emergency
disable on standing authorization still fails closed independently.
Expiry fails closed without revocation. A new A may set `revoked=true`
to end the window early.

## Tokens

1. `OPERATOR_LANE3_STATSEDGE_PAPER_ECONOMIC_ADMISSION_WINDOW_RENEWED`
   naming Option A or B, exact A commit/tree after independent PASS.
2. Exact integration of that A onto then-current main.

Lane 3 ADR-0017 already Accepted token
`OPERATOR_ADR0017_STATSEDGE_PAPER_ECONOMIC_ADMISSION_OPTION_A_ACCEPTED`
is not repeated.

## Procedure

Follow `docs/lane3/economic-admission-dual-sa-procedure.md`. Lane 3
ADR-0017 is already Accepted, so renewal descendant A updates the
public JSON, CURRENT_STATE, and journal only. Do not rewrite the ADR
Decision.

Proposed live-shaped JSON for Operator review lives at
`docs/lane1/proposed_economic_admission_renewal.json`. It uses exactly
the evaluator key set. It is **not** the runtime path
(`docs/connectivity/...`). Copy it onto Dual S+A descendant A only
after the Operator selects Option A or B. If Option B is selected,
replace `expires_at` with `1798682400` before that copy. Extra keys
would make `economic_admission_effective()` fail closed.

## Blocking effect

Until 21:00 ET today, Track B admission remains True on current main.
After `1798077600` without this renewal as an ancestor of
`origin/main`, `economic_admission_effective()` is False. That blocks
StatsEdge economic dispatch. It does not block Track A fill persist
or a later attended close of the existing long.

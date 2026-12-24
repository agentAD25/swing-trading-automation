# Lane 3A PR #185 Operator decisions — not issued

These tokens are prepared by Lane 1. They are not issued. They are not
OAuth consent, credential enrollment, or broker authority. Do not
treat this file as an authenticated grant.

ADR-0019 remains Proposed until the Human Operator issues token 1 for
the independently verified reconciled SHA/tree. Lane 1 will not
silently accept it.

## 1. ADR-0019 Option A acceptance

`OPERATOR_ADR0019_LANE3A_OFFLINE_WINDOWS_CREDENTIAL_CUSTODY_OPTION_A_ACCEPTED`

Bind only to the independently verified reconciled PR #185 descendant
(commit/tree named after `INDEPENDENT_EXACT_TREE_PASS` of that
descendant). Option A: separate Lane 3A target
`swing-trading/lane3a/gmail/dev/refresh-token`; production StatsEdge
target `swing-trading/lane3/gmail/dev/refresh-token` isolated;
Desktop OAuth `gmail.readonly` + `gmail.send` with PKCE S256; PAPER
only; zero brokerage; `LIVE` denied.

This token does not enroll credentials, open Google consent, send
mail, or authorize Alpaca.

## 2. Exact canonical integration

`LANE1_PR185_RECONCILED_EXACT_INTEGRATION_AUTHORIZED`

One non-forced fast-forward of the independently verified reconciled
commit/tree onto then-canonical main `f081791705498fff14bf064e9ef2357307f83ad4`
/ `017fc4cd055a7b53346f41f92aa599fe75b07010` unless main has moved.
GitHub predicted merge SHAs are forbidden. Prior PASS of `c214937`
does not transfer.

## 3. Authenticated sender is the configured mailbox

`OPERATOR_LANE3A_AUTHENTICATED_SENDER_IS_CONFIGURED_MAILBOX`

Issue only after Desktop OAuth profile check shows the authenticated
Gmail account equals the already configured recipient/reply mailbox.
Do not re-enter recipient or reply addresses. This is not a second
send authorization.

## Existing one-test-send authorization (already issued)

The Operator previously said: "I authorize the send."

Carry-forward: exactly one Gmail test send to the already configured
recipient, under source-bound controls, after tokens 1–3, Google
consent, Lane 3A-only custody enrollment, and source-bound grants are
effective. Not authorized: additional recipients, retries after
UNKNOWN, bulk acquisition, scheduling, Gmail account modification,
Alpaca orders, `LIVE`.

## Later operational tokens (not this file's issuance)

- Desktop OAuth consent for Lane 3A scopes
- Lane 3A-only Credential Manager enrollment
- Source-bound send grant (budget 1) and reply grant (list 2 / GET 5)

Those remain fail-closed until separately authorized. Production
StatsEdge token must not be read, overwritten, or migrated.

# Lane 3A attended Windows commissioning packet

Classification until Lane 1 integration of this certified source, sender
confirmation, operational authority, OAuth consent, custody enrollment, and
source-bound grants are effective:

`LANE3A_ACCEPTED_ADR0019_COMMISSIONING_SOURCE_PENDING_OPERATIONAL_GATES`

Real addresses and secrets stay in ignored local files only. This packet does
not itself perform OAuth consent, credential writes, Gmail provider calls,
broker submission, or `LIVE`.

## Bound source

Launch only from the independently certified successor worktree. The driver
prints the current HEAD commit and tree. A dirty worktree fails closed.
The ignored local mailbox file must be present in that worktree and must
not be committed.

Parent published head before this repair:

`abbcc40848f04e2757d8246ab5fe07909e7f475d` /
`cf0d49039c8818e5a1cab4d98766009041e9e0cb`

Failed combined source that exposed the stale Proposed-ADR tests:

`167eddda39390455f016890b07a1976d523f8db5` /
`3844a178e35343ab634ddb2a4150835f7dac59bf`

Those identities are not transferred to this descendant. Launch the tree
printed by the driver. This descendant cannot embed its own hash.

Worktree: `D:\SwingTrade\lane3a-commissioning-driver`

Do not launch from `D:\SwingTrade\lane1-pr185-reconcile` or
`D:\SwingTrade\lane3a-trade-completion`.

Production StatsEdge custody target, never used by this packet:

`swing-trading/lane3/gmail/dev/refresh-token`

Lane 3A custody target:

`swing-trading/lane3a/gmail/dev/refresh-token`

## Driver

Exact driver paths:

- `scripts/lane3a_commissioning_driver.ps1`
- `scripts/lane3a_commissioning_driver.py`

PowerShell 5.1 launch:

```powershell
$ErrorActionPreference = "Stop"
Set-Location "D:\SwingTrade\lane3a-commissioning-driver"
powershell -NoProfile -File .\scripts\lane3a_commissioning_driver.ps1
```

The Operator already issued
`OPERATOR_ADR0019_LANE3A_OFFLINE_WINDOWS_CREDENTIAL_CUSTODY_OPTION_A_ACCEPTED`
as design/policy. Lane 1 recorded Accepted Option A on successor
`828ab1053d4d3f42a7a3cd6a7d6a391ad98efeff`. This specialist branch keeps
the ADR file Status Proposed so Lane 1 can preserve that Accepted record
during canonical reconciliation. This branch does not silently import or
rewrite that record.

While this branch's ADR file remains Proposed, the driver reports
`ADR0019_PROPOSED`, exits 2, and makes zero Gmail or credential calls.
When ADR-0019 is Accepted, that design gate clears and the driver still
fails closed on the next unmet operational gate: recipient, sender,
operational authority, or source-bound grants.

Accepted ADR-0019 is not operational permission. Native custody, Desktop
OAuth consent, token exchange, refresh-token write, and grant issuance
require ignored `.lane3a-operational.json` bound to the exact commit and
tree and signed by the Human Operator. Unsigned schema-valid JSON, a
process HMAC, a caller boolean, an Accepted ADR, or a one-send grant
cannot substitute. Missing, unsigned, wrongly signed, stale, revoked,
wrong-source, wrong-SID, or world-writable authority fails closed. The
driver does not auto-create grants.

When every required gate is effective, the same command continues through
Desktop OAuth, Lane 3A-only enrollment, source-bound grants, one send,
bounded reply intake, correlation, acceptance-only recording, and replay
rejection. It does not flip `TRADE_COMPLETION_EMAIL_WORKFLOW_ENABLED`.
An UNKNOWN send is persisted atomically and is not retried.

## Required identities

- Approval recipient and reply mailbox: already configured locally
- Sender identity: pending Operator confirmation that the configured mailbox
  is the account to authenticate for sending
- Feature gate: `TRADE_COMPLETION_EMAIL_WORKFLOW_ENABLED=False`

## Required Operator actions after this source is certified

1. Confirm the authenticated Gmail sender is the configured mailbox.
2. Issue source-exact operational authority for OAuth enrollment and Lane 3A
   custody.
3. Complete Google Desktop OAuth consent for both required scopes.
4. Allow Lane 3A-only refresh-token enrollment at the Lane 3A target.
5. Issue source-bound send and reply grants.
6. Send one genuine reply to the commissioning request.

ADR-0019 Option A is already accepted as design/policy. It is not a
second design decision. Actual operational authority, Google OAuth
consent, credential enrollment, sender confirmation, and real Gmail
sending remain separate operational gates.

The Operator already authorized one bounded Gmail test send after those
gates. Integration of this successor remains a separate Lane 1 decision.

## Required grants and budgets

- Separate operational authority for Desktop OAuth and Lane 3A custody
- Separate Desktop OAuth consent for `gmail.readonly` and `gmail.send`
- Lane 3A-only refresh-token enrollment
- Source-bound send grant, budget 1
- Source-bound reply grant, list budget 2 and GET budget 5
- Direct `LiveGmailPort.get_message` calls consume the same durable GET budget
- Discovery query: `in:inbox subject:"TRADE APPROVAL REQUIRED"`

## Attended procedure after gates are effective

1. Verify exact source SHA/tree.
2. Confirm the authenticated Gmail sender.
3. Verify the already configured recipient/reply mailbox.
4. Confirm sender/recipient identity relationship.
5. Verify source-exact operational authority.
6. Complete Google Desktop OAuth consent. Do not bypass consent.
7. Store the refresh token only at the Lane 3A target.
8. Verify scope and mailbox identity without revealing secrets.
9. Establish authentic send and reply grants.
10. Activate commissioning without flipping the committed feature gate.
11. Send exactly one approval-request message.
12. Reconcile the actual provider response. If UNKNOWN, do not retry.
13. Obtain one genuine Operator reply.
14. Retrieve the reply within the list/GET budget.
15. Validate request, digest, and revision correlation.
16. Require attended confirmation. Do not manufacture economic approval from
    a test message.
17. Record acceptance-only email evidence. Do not create an executable broker
    instruction.
18. Replay the same reply and require no second approval.
19. Verify no Alpaca submission.
20. Produce sanitized acceptance evidence.
21. Roll back Lane 3A grants only if required.

## Rollback and UNKNOWN

If the send outcome is unknown, do not retry. Revoke Lane 3A grants, leave
the production StatsEdge token and poller unchanged, and leave Lane 2A and
Lane 4A unchanged.

## Acceptance evidence

Sanitized evidence records send outcome, reply count, zero broker orders, and
`executable_trade=false`. Synthetic tests are not live acceptance.

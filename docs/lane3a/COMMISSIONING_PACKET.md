# Lane 3A attended Windows commissioning packet

Classification until Lane 1 integration of this certified source, sender
confirmation, OAuth consent, custody enrollment, and source-bound grants
are effective:

`LANE3A_COMMISSIONING_DRIVER_SOURCE_PENDING_OPERATIONAL_GATES`

Real addresses and secrets stay in ignored local files only. This packet does
not itself perform OAuth consent, credential writes, Gmail provider calls,
broker submission, or `LIVE`.

## Bound source

Launch only from the independently certified successor worktree. The driver
prints the current HEAD commit and tree. A dirty worktree fails closed.
The ignored local mailbox file must be present in that worktree and must
not be committed.

Parent published head before this policy-continuity correction:

`744cb5c9ebd350000d9fbfcdab7835bf771910b2` /
`56f2b0ee024ad8d0f32f8ed8efc833518320705d`

Certified executable predecessor:

`7419ad227148a3313a69b2a153490240445e6f6d` /
`38a942c54a015048a12cf9c5dbae62b4ada5de8c`

Predecessor verifier: `0661837f-7a01-4fbd-90a8-9cf5b1ddc440`

Those PASSes are not transferred to this descendant. Launch the tree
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
rewrite that record. While this branch's ADR file remains Proposed, the
driver reports `ADR0019_PROPOSED`, exits 2, and makes zero Gmail or
credential calls.

When every required gate is effective, the same command continues through
Desktop OAuth, Lane 3A-only enrollment, source-bound grants, one send,
bounded reply intake, correlation, acceptance-only recording, and replay
rejection. It does not flip `TRADE_COMPLETION_EMAIL_WORKFLOW_ENABLED`.

## Required identities

- Approval recipient and reply mailbox: already configured locally
- Sender identity: pending Operator confirmation that the configured mailbox
  is the account to authenticate for sending
- Feature gate: `TRADE_COMPLETION_EMAIL_WORKFLOW_ENABLED=False`

## Required Operator actions after this source is certified

1. Confirm the authenticated Gmail sender is the configured mailbox.
2. Complete Google Desktop OAuth consent for both required scopes.
3. Allow Lane 3A-only refresh-token enrollment at the Lane 3A target.
4. Send one genuine reply to the commissioning request.

ADR-0019 Option A is already accepted as design/policy. It is not a
second design decision. Actual Google OAuth consent, credential
enrollment, sender confirmation, and real Gmail sending remain separate
operational gates.

The Operator already authorized one bounded Gmail test send after those
gates. Integration of this successor remains a separate Lane 1 decision.

## Required grants and budgets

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
5. Complete Google Desktop OAuth consent. Do not bypass consent.
6. Store the refresh token only at the Lane 3A target.
7. Verify scope and mailbox identity without revealing secrets.
8. Establish authentic send and reply grants.
9. Activate commissioning without flipping the committed feature gate.
10. Send exactly one approval-request message.
11. Reconcile the actual provider response. If UNKNOWN, do not retry.
12. Obtain one genuine Operator reply.
13. Retrieve the reply within the list/GET budget.
14. Validate request, digest, and revision correlation.
15. Require attended confirmation. Do not manufacture economic approval from
    a test message.
16. Record acceptance-only email evidence. Do not create an executable broker
    instruction.
17. Replay the same reply and require no second approval.
18. Verify no Alpaca submission.
19. Produce sanitized acceptance evidence.
20. Roll back Lane 3A grants only if required.

## Rollback and UNKNOWN

If the send outcome is unknown, do not retry. Revoke Lane 3A grants, leave
the production StatsEdge token and poller unchanged, and leave Lane 2A and
Lane 4A unchanged.

## Acceptance evidence

Sanitized evidence records send outcome, reply count, zero broker orders, and
`executable_trade=false`. Synthetic tests are not live acceptance.

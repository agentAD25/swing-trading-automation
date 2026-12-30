# Lane 1 attended Windows commissioning overlay for reconciled PR #185

This overlay does not replace `docs/lane3a/COMMISSIONING_PACKET.md`. It
binds the PowerShell 5.1 preflight to the Lane 1 reconciled worktree and
records the remaining Operator tokens. It does not itself perform OAuth
consent, credential writes, Gmail provider calls, broker submission, or
`LIVE`.

Classification until Operator tokens 1–3 are issued and independent PASS
is effective:

`LANE1_LANE3A_OPERATOR_DECISION_REQUIRED`

## Bound worktree

`D:\SwingTrade\lane1-pr185-reconcile`

Branch: `cursor/lane1-pr185-reconcile`

Do not launch from `D:\SwingTrade\lane3a-trade-completion`. That checkout
remains the specialist PR #185 head `c214937` and must not be mutated.

Production StatsEdge checkout remains:

`D:\swing-trading-automation` at `70e20d191d0f0abe9a5ad12562fafc2aaee2b63a`

Do not move it. Do not read `swing-trading/lane3/gmail/dev/refresh-token`.

Lane 3A custody target:

`swing-trading/lane3a/gmail/dev/refresh-token`

## Existing one-test-send authorization

The Operator already said: "I authorize the send."

Exactly one Gmail test send to the already configured recipient after
tokens 1–3, Google Desktop consent, Lane 3A-only enrollment, and
source-bound grants. Not authorized: extra recipients, UNKNOWN retry,
bulk acquisition, scheduling, Gmail account modification, Alpaca,
`LIVE`.

## Operator tokens still required

Prepared in `docs/lane1/lane3a_pr185_operator_decisions.md`. Not issued.

1. `OPERATOR_ADR0019_LANE3A_OFFLINE_WINDOWS_CREDENTIAL_CUSTODY_OPTION_A_ACCEPTED`
2. `LANE1_PR185_RECONCILED_EXACT_INTEGRATION_AUTHORIZED`
3. `OPERATOR_LANE3A_AUTHENTICATED_SENDER_IS_CONFIGURED_MAILBOX`

Token 3 is issued only after the authenticated Gmail profile equals the
already configured mailbox. Do not re-enter recipient or reply addresses.

## PowerShell 5.1 preflight

This is the attended identity check. It sends no mail and reads no
refresh token.

```powershell
$ErrorActionPreference = "Stop"
Set-Location "D:\SwingTrade\lane1-pr185-reconcile"
powershell -NoProfile -File .\scripts\lane3a_commissioning_preflight.ps1
```

Expected while Operator authorization remains pending:

- `sender_confirmed=false` until token 3
- `send_authorized=false`
- `reply_authorized=false`
- `commissioning_active=false`
- `broker_submissions=0`
- `feature_gate=false`
- recipient and reply configured
- Lane 3A custody target named
- production credential unread
- `PRODUCTION_HEAD=70e20d191d0f0abe9a5ad12562fafc2aaee2b63a`

The Python helper quotes `HEAD^{tree}` as a git argv, so PowerShell 5.1
does not expand it.

## Certified real execution path

`TRADE_COMPLETION_EMAIL_WORKFLOW_ENABLED` remains `False`. Live HTTPS
opens only when `activate_commissioning(...)` has issued an in-process
activation. That function requires a loaded grant file, Lane 3A custody
presence, exact scopes, mailbox hash, PAPER-only, and
`broker_authorized=False`. A grant file alone does not open the network.

`workflow.py` still requires the feature-gate constant, so the Gmail
round-trip remains non-executable as a trade.

There is no attended OAuth/enroll/send/intake CLI on this tree. After
tokens 1–3, Lane 3A must supply that driver. See
`docs/lane1/lane3a_pr185_specialist_handoff.md`.

## Procedure after tokens 1–3 (do not run in this assignment)

1. Exact SHA/tree from `git rev-parse HEAD` and `git rev-parse "HEAD^{tree}"`.
2. Operator token 3 after authenticated mailbox equals configured mailbox.
3. Google Desktop OAuth for `gmail.readonly` and `gmail.send` with PKCE S256.
4. Lane 3A-only Credential Manager enrollment at the Lane 3A target.
5. Authenticated account and scope verification.
6. Source-bound send grant budget 1 and reply grant list 2 / GET 5.
7. One authorized Gmail request send.
8. Actual receipt verification.
9. One genuine reply.
10. Authorized reply intake.
11. Required attended confirmation.
12. Logical approval and replay rejection.
13. Zero broker orders.
14. Sanitized acceptance evidence.
15. Safe rollback: revoke Lane 3A grants only; leave production StatsEdge,
    PAPER runtime, Lane 2A, and Lane 4A unchanged.

If the send outcome is UNKNOWN, do not retry.

Do not require redundant typed passphrases for this bounded attended
launch beyond the three named Operator tokens and Google consent.

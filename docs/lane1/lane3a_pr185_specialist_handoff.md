# Lane 3A specialist handoff after PR #185 Lane 1 reconcile

Lane 1 did not modify `feature/lane3a-operator-trade-completion` or
`D:\SwingTrade\lane3a-trade-completion`. Specialist executable blobs for
`src/swingtrade/lane3a/gmail_live.py` and
`src/swingtrade/lane3a/gmail_activation.py` are unchanged from
`c214937ca5225047dc1733cf5b2dd95bd4834023`.

## Required attended driver

The certified modules can open a live HTTPS opener through
`activate_commissioning` while `TRADE_COMPLETION_EMAIL_WORKFLOW_ENABLED`
stays `False`. There is no attended Windows CLI that:

1. Runs Desktop OAuth consent for both required scopes.
2. Enrolls only `swing-trading/lane3a/gmail/dev/refresh-token`.
3. Writes the source-bound grant file.
4. Calls `activate_commissioning`.
5. Sends exactly one approval request.
6. Intakes one reply under list budget 2 and GET budget 5.
7. Refuses Alpaca submission.

Do not improvise a Gmail POST from chat. Supply one PowerShell 5.1
attended driver bound to the independently verified reconciled SHA/tree
after Operator tokens 1–3 exist. Keep the production StatsEdge target
unread.

## Live GET budget

`GmailReplyIntake` caps GET at `INTAKE_GET_BUDGET` (5).
`LiveGmailPort.get_message` increments `get_calls` with no cap. If a
caller uses the live port without the intake adapter, GET is uncapped.
Cap `LiveGmailPort.get_message` at 5 or refuse callers that bypass
`GmailReplyIntake`.

## Activation ceremony

`activate_commissioning` authenticates a grant file plus custody. It does
not consume a named Operator token string. That is acceptable only if the
grant file is the Operator artifact and is not committed. Do not add a
passphrase prompt for the bounded one-send launch.

## Out of scope for this handoff

Lane 2A and Lane 4A remain separate. Do not pull their unfinished source
into PR #185. The first Gmail round-trip must remain non-executable as a
trade.

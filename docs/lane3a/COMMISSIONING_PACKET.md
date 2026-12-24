# Lane 3A attended Windows commissioning packet

Classification until Operator grant:
`LANE3A_GMAIL_LIVE_TRANSPORT_SOURCE_CERTIFIED_COMMISSIONING_GRANT_PENDING`

Real addresses and secrets stay in ignored local files only. This packet does
not authorize OAuth consent, credential writes, Gmail provider calls, broker
submission, or `LIVE`.

## Bound source

Fill the independently certified commit and tree after verification.

Worktree: `D:\SwingTrade\lane3a-trade-completion`

## Required identities

- Approval recipient and reply mailbox: already configured locally; do not
  re-enter them into Git or chat
- Sending account: unconfirmed. Preferred design is the same mailbox after
  authenticated profile check and Operator confirmation

## Required grants before any send

1. Operator confirms the authenticated sending account.
2. Incremental OAuth consent on the existing Desktop client adding
   `https://www.googleapis.com/auth/gmail.send`, storing the new refresh token
   at `swing-trading/lane3a/gmail/dev/refresh-token`.
3. Do not modify `swing-trading/lane3/gmail/dev/refresh-token`.
4. Separate Lane 3A send grant and reply-intake grant bound to the certified
   SHA/tree.
5. Reply discovery uses `in:inbox subject:"TRADE APPROVAL REQUIRED"`.
   `label:Lane3AApprovalReplies` is optional and is not auto-applied.
6. One-send and one-reply acceptance limits.
7. Attended confirmation after the genuine reply.

## Feature gate

Keep `TRADE_COMPLETION_EMAIL_WORKFLOW_ENABLED=False` until the Operator
knowingly launches this source-bound packet after the grants above are
effective.

## Reviewed preflight

Run from `D:\SwingTrade\lane3a-trade-completion`. This preflight does not send
mail, read the production refresh token, or submit a broker order.

```powershell
$ErrorActionPreference = "Stop"
Set-Location "D:\SwingTrade\lane3a-trade-completion"
$commit = git rev-parse HEAD
$tree = git rev-parse "HEAD^{tree}"
Write-Host "LANE3A_COMMIT=$commit"
Write-Host "LANE3A_TREE=$tree"
$prod = git -C "D:\swing-trading-automation" rev-parse HEAD
Write-Host "PRODUCTION_HEAD=$prod"
if ($prod -ne "70e20d191d0f0abe9a5ad12562fafc2aaee2b63a") {
  throw "PRODUCTION_CHECKOUT_CHANGED"
}
$env:PYTHONPATH = "D:\SwingTrade\lane3a-trade-completion\src"
py -3 -c "from swingtrade.lane3a.gmail_commission import commissioning_preflight; from swingtrade.lane3a.gmail_grant import SourceIdentity; import json,subprocess; commit=subprocess.check_output(['git','rev-parse','HEAD'], text=True).strip(); tree=subprocess.check_output(['git','rev-parse','HEAD^{tree}'], text=True).strip(); print(json.dumps(commissioning_preflight(SourceIdentity(commit, tree)), sort_keys=True))"
```

Expected preflight while grants remain pending:

- `sender_confirmed=false`
- `send_authorized=false`
- `reply_authorized=false`
- `broker_submissions=0`
- recipient and reply configured
- same mailbox true

## One-shot campaign after grants are effective

1. Re-run the preflight and require exact certified SHA/tree.
2. Verify authenticated Gmail profile hash matches the confirmed sender.
3. Verify granted scopes include `gmail.readonly` and `gmail.send`.
4. Verify Lane 3A custody target exists and the production StatsEdge target
   was not overwritten.
5. Verify separate send and reply grants.
6. Enable the feature gate only for this attended campaign.
7. Send exactly one approval request.
8. If the send outcome is `UNKNOWN`, reconcile before any retry.
9. Confirm the request is present in the authenticated mailbox.
10. Obtain one genuine Operator reply to that request.
11. Retrieve with the discovery query and authenticate correlation.
12. Validate completed entry, stop, and target.
13. Obtain attended economic confirmation.
14. Commit one logical approval through the available approved persistence
    boundary.
15. Replay the same response and require no second approval.
16. Record sanitized evidence only.
17. Verify zero broker submissions.

Do not install a reply-poll scheduler.
Do not submit an Alpaca order.
Do not mutate production PostgreSQL.

## Unknown send

If the provider outcome is unknown, do not retry. Reconcile by the stable
outgoing identity first.

## Rollback

Revoke the Lane 3A send and reply-intake grants, leave the feature gate false,
leave the production StatsEdge token and poller unchanged, and leave Lane 2
and Lane 4 unchanged.

## Acceptance evidence

One sent request, verified receipt, one genuine reply, authorized ingest,
correlation, completed economics, one approval, replay rejection, zero broker
orders.

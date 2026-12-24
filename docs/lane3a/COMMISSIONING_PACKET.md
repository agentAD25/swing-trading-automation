# Lane 3A attended Windows commissioning packet

Classification until Operator authorization:
`LANE3A_COMMISSIONING_READY_OPERATOR_AUTHORIZATION_REQUIRED`

Real addresses and secrets stay in ignored local files only. This packet does
not itself perform OAuth consent, credential writes, Gmail provider calls,
broker submission, or `LIVE`. Launching the reviewed preflight below is the
attended check. Real consent and one-shot send remain later Operator acts.

## Bound source

Independently certified implementation candidate:

- Commit: `d8e5beca1e0d72b265e031fc69efbf7dee35f832`
- Tree: `8d32ec8a556eacd448ba3ccc7c3a836c04adf21d`
- Verifier: `b15b1a09-cb7d-408d-a0f4-5c568b28c721`
- Result: `INDEPENDENT_EXACT_TREE_PASS`

A later packet-only descendant must be re-verified before launch. The
preflight prints the current HEAD commit and tree. A dirty worktree fails
closed.

Worktree: `D:\SwingTrade\lane3a-trade-completion`

Production StatsEdge custody target, never used by this packet:

`swing-trading/lane3/gmail/dev/refresh-token`

Lane 3A custody target:

`swing-trading/lane3a/gmail/dev/refresh-token`

## Required identities

- Approval recipient and reply mailbox: already configured locally; do not
  re-enter them into Git or chat
- Sending account: unconfirmed until authenticated Gmail profile check and
  Operator confirmation
- Preferred design: sender and recipient are the same mailbox after that check

## Google Desktop OAuth facts

Source: Google, "OAuth 2.0 for Desktop Apps",
https://developers.google.com/identity/protocols/oauth2/native-app, accessed
2026-12-24.

- Incremental authorization is not supported for installed apps or devices.
- The existing StatsEdge refresh token does not gain `gmail.send` automatically.
- Lane 3A uses a separate Desktop authorization requesting both
  `https://www.googleapis.com/auth/gmail.readonly` and
  `https://www.googleapis.com/auth/gmail.send` with PKCE S256.
- The resulting refresh token is stored only at the Lane 3A target.

## Feature gate

Keep `TRADE_COMPLETION_EMAIL_WORKFLOW_ENABLED=False`.

Commissioning activation requires all of:

- exact certified source SHA/tree
- authenticated local private grant file
- Lane 3A custody identity
- verified OAuth scopes
- verified Gmail mailbox identity
- separate send and reply capabilities
- valid grant expiration and revocation state
- one-send budget
- two-list / five-GET reply budget
- real endpoint allowlist
- PAPER-only workflow context
- zero brokerage authorization

A grant file, environment variable, caller flag, or fixture object alone does
not activate Gmail network operations.

## Reviewed preflight

Run from `D:\SwingTrade\lane3a-trade-completion`. This preflight does not send
mail, read either refresh token, enroll credentials, or submit a broker order.

```powershell
$ErrorActionPreference = "Stop"
Set-Location "D:\SwingTrade\lane3a-trade-completion"
$commit = git rev-parse HEAD
$tree = git rev-parse "HEAD^{tree}"
Write-Host "LANE3A_COMMIT=$commit"
Write-Host "LANE3A_TREE=$tree"
$status = git status --porcelain
if ($status) { throw "WORKTREE_DIRTY" }
$prod = git -C "D:\swing-trading-automation" rev-parse HEAD
Write-Host "PRODUCTION_HEAD=$prod"
if ($prod -ne "70e20d191d0f0abe9a5ad12562fafc2aaee2b63a") {
  throw "PRODUCTION_CHECKOUT_CHANGED"
}
$env:PYTHONPATH = "D:\SwingTrade\lane3a-trade-completion\src"
py -3 -c "from swingtrade.lane3a.gmail_commission import commissioning_preflight; from swingtrade.lane3a.gmail_grant import SourceIdentity; from swingtrade.lane3a.gate import TRADE_COMPLETION_EMAIL_WORKFLOW_ENABLED; import json,subprocess; commit=subprocess.check_output(['git','rev-parse','HEAD'], text=True).strip(); tree=subprocess.check_output(['git','rev-parse','HEAD^{tree}'], text=True).strip(); report=commissioning_preflight(SourceIdentity(commit, tree)); report['feature_gate']=TRADE_COMPLETION_EMAIL_WORKFLOW_ENABLED; print(json.dumps(report, sort_keys=True))"
```

Expected preflight while Operator authorization remains pending:

- `sender_confirmed=false` until the Operator confirms the sending account
- `send_authorized=false`
- `reply_authorized=false`
- `commissioning_active=false`
- `broker_submissions=0`
- `feature_gate=false`
- recipient and reply configured
- same mailbox true
- Lane 3A custody target named
- production credential unread

## Attended procedure after Operator authorization

Do not start this section until the Operator has authorized OAuth consent,
Lane 3A custody enrollment, and the one-shot campaign for the certified
SHA/tree.

1. Verify exact source SHA/tree against the independently certified candidate.
2. Confirm the actual Gmail sender account.
3. Verify the already configured recipient/reply mailbox.
4. Confirm the sender/recipient identity relationship.
5. Obtain required Operator OAuth and custody authorization.
6. Run the separately approved Desktop OAuth consent for both required scopes.
7. Store the refresh token at `swing-trading/lane3a/gmail/dev/refresh-token`.
8. Verify scope and mailbox identity without revealing secrets.
9. Establish authentic send and reply grants bound to the certified SHA/tree.
10. Verify the commissioning feature gate remains default-denied until
    activation succeeds.
11. Send exactly one approval-request message.
12. Verify Gmail acknowledgment and receipt.
13. Obtain one genuine Operator reply.
14. Retrieve the reply within the accepted budget using
    `in:inbox subject:"TRADE APPROVAL REQUIRED"`.
15. Validate reply provenance, economics, and revision.
16. Require attended economic confirmation.
17. Record one accepted approval state.
18. Replay the same reply without creating another approval.
19. Verify no Alpaca submission.
20. Produce sanitized acceptance evidence.
21. Revoke or disable commissioning capabilities as required.

Do not install a reply-poll scheduler.
Do not submit an Alpaca order.
Do not mutate production PostgreSQL.
Do not read, overwrite, replace, delete, migrate, or revoke the production
StatsEdge credential.

## Unknown send

If the provider outcome is unknown, do not retry. Reconcile by the stable
outgoing identity first.

## Rollback

Revoke the Lane 3A send and reply-intake grants, leave the feature gate false,
leave the production StatsEdge token and poller unchanged, and leave Lane 2
and Lane 4 unchanged. Delete only the Lane 3A custody target if rollback of
enrollment is required.

## Acceptance evidence

One sent request, verified receipt, one genuine reply, authorized ingest,
correlation, completed economics, one approval, replay rejection, zero broker
orders. Synthetic tests are not live acceptance.

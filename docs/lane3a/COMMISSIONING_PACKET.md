# Lane 3A attended Windows commissioning packet

Classification until Operator grant:
`LANE3A_GMAIL_TRANSPORT_INDEPENDENTLY_CERTIFIED_COMMISSIONING_PENDING`

Real addresses and secrets stay in ignored local files only.

## Bound source

Fill the independently certified commit and tree after verification.

## Required identities

- Authenticated sender account: Operator confirmation required
- Recipient and reply mailbox: already configured locally; do not re-enter
  them into Git or chat

## Required grants

1. Confirm the sending account.
2. Incremental OAuth consent adding
   `https://www.googleapis.com/auth/gmail.send` if the current token is
   readonly-only.
3. Separate reply-intake grant for `label:Lane3AApprovalReplies` with its own
   checkpoint and budget. Do not reuse `label:StatsEdgeSignals`.
4. Keep custody at `swing-trading/lane3/gmail/dev/refresh-token`.
5. Bind the grant to the certified SHA/tree.
6. One-send and one-reply acceptance limits.
7. Attended confirmation after the genuine reply.

## Feature gate

Keep `TRADE_COMPLETION_EMAIL_WORKFLOW_ENABLED=False` until the Operator
knowingly launches this source-bound packet.

## Unknown send

If the provider outcome is unknown, do not retry. Reconcile by the stable
outgoing identity first.

## Rollback

Revoke the send and reply-intake grants, leave the feature gate false, and
leave the StatsEdge poller, Lane 2 runtime, and Lane 4 database unchanged.

## Acceptance evidence

One sent request, verified receipt, one genuine reply, authorized ingest,
correlation, completed economics, one approval, replay rejection, zero broker
orders.

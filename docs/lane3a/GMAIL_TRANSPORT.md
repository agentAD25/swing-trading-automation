# Lane 3A Gmail transport

Default state: send and reply intake denied. Import, install, or merge does
not start polling or send mail.

## Send

Required additional scope: `https://www.googleapis.com/auth/gmail.send`

The current production grant remains
`https://www.googleapis.com/auth/gmail.readonly`.

The send adapter validates grant, source SHA/tree, custody target, sender,
recipient, request correlation, and provider acknowledgment. Timeout or crash
after acknowledgment is `UNKNOWN` and is not retried automatically.

## Reply intake

Selector: `label:Lane3AApprovalReplies`

The StatsEdge selector `label:StatsEdgeSignals` is refused.

Intake uses a separate checkpoint, list/get budget, and campaign binding.
`gmail.readonly` can read replies only after a separate operational grant.
The existing StatsEdge private grant is not expanded.

## Custody

Reuse `swing-trading/lane3/gmail/dev/refresh-token`. Do not create a second
OAuth framework. Incremental consent is required before a readonly token can
send. This document does not authorize that consent.

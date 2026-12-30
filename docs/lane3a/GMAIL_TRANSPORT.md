# Lane 3A Gmail transport

Default state: send and reply intake denied. Import, install, or merge does
not start polling or send mail.

## Send

Required additional scope: `https://www.googleapis.com/auth/gmail.send`

The current production grant remains
`https://www.googleapis.com/auth/gmail.readonly` on
`swing-trading/lane3/gmail/dev/refresh-token`.

Live send uses `POST https://gmail.googleapis.com/gmail/v1/users/me/messages/send`
with Gmail base64url MIME. A caller-supplied grant object or test boolean
cannot enable that network path. Only a locally authenticated Lane 3A grant
bound to `swing-trading/lane3a/gmail/dev/refresh-token` can.

Timeout or crash after acknowledgment is `UNKNOWN` and is not retried
automatically.

## Reply intake

Default discovery query:

`in:inbox subject:"TRADE APPROVAL REQUIRED"`

Optional label, only after a one-time Operator filter or manual assignment:

`label:Lane3AApprovalReplies`

Gmail does not apply that label merely because the name exists. This source
does not mutate labels.

The StatsEdge selector `label:StatsEdgeSignals` is refused.

Intake uses a separate checkpoint, list/get budget, and campaign binding.
`gmail.readonly` can read replies only after a separate Lane 3A operational
grant. The existing StatsEdge private grant is not expanded.

## Custody

Google Desktop OAuth does not support incremental authorization. Request
`gmail.readonly` and `gmail.send` together, then store the Lane 3A refresh
token at `swing-trading/lane3a/gmail/dev/refresh-token`.

Do not overwrite `swing-trading/lane3/gmail/dev/refresh-token`.
Reuse the existing Google Desktop OAuth client if it can request both scopes.
Real Credential Manager enrollment and OAuth consent remain unauthorized until
a later Operator decision.

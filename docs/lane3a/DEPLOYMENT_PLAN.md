# Lane 3A deployment plan

Default state: `TRADE_COMPLETION_EMAIL_WORKFLOW_ENABLED=False`.

The feature does not become effective because source is imported, deployed,
or a PR is merged.

## Exact deployable source identity

Record the independently verified commit and tree after verification. This
plan does not deploy.

## Required authorization

- Operator acceptance of Lane 3A source
- Independent exact-tree verification
- Lane 1 integration proposal
- Separate Gmail send-scope decision if outbound Gmail is selected
- Separate reply-intake selector decision
- Operator-selected recipient and reply addresses
- Lane 4 durability before claiming durable approval
- Lane 2A before claiming protective/time-based execution

## Gmail scopes

Current authorized scope remains read-only StatsEdge intake. Send is not granted.
Do not change `label:StatsEdgeSignals`. Reply discovery uses
`in:inbox subject:"TRADE APPROVAL REQUIRED"` with an independent checkpoint
and budget. `label:Lane3AApprovalReplies` is optional and is not auto-applied.

## Credential custody

No credentials in Git. Future Lane 3A send credentials, if authorized, use
`swing-trading/lane3a/gmail/dev/refresh-token`. Do not overwrite the
production StatsEdge refresh token.

## Scheduler isolation

Do not change the running four-hour StatsEdge poller. Reply ingestion must
not share that task's checkpoint.

## Rollback and revocation

Set the feature gate false. Revoke outstanding approval requests. Do not
delete Lane 4 economic receipts.

## Commissioning

One attended PAPER-only email round-trip after Operator setup. Zero broker
submission during that email test.

## Post-deployment observation

Confirm poller health, no duplicate approval sends, no LIVE host, and
feature gate still authorization-bound.

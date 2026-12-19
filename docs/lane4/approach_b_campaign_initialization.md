# Approach B campaign and evidence initialization

- Recorded: 2026-12-19
- Status: prepared. Not executed against production paths.
- Not authorization.

Designated paths:

- `D:\SwingTrade\stage-f-session\dev-schema-bootstrap\approach-b\campaign-state.txt`
- `D:\SwingTrade\stage-f-session\dev-schema-bootstrap\approach-b\evidence.jsonl`

These paths are distinct from authority. Their existence does not
authorize database execution. A missing pin, missing signature, or
missing Operator execution decision still fails closed.

`initialize_approach_b_deployment()` creates `NOT_STARTED` campaign
state and an empty evidence file only when:

- both paths are absolute and outside source
- the campaign file is absent
- the journal is absent
- the lock file is absent
- the evidence file is absent

An existing or ambiguous campaign is refused. Initialization does not
connect to PostgreSQL.

Do not initialize the production paths without a later applicable
Operator authorization. Tests use temporary directories only.

Decision 3 must be signed against the final trust-anchor pin commit,
tree, and runtime hashes. Do not sign against
`5ae07b67a821be60e6ed276d630520c935ead1ec`.

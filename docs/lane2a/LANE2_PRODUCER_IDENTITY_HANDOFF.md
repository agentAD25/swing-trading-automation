# Lane 2A → Lane 2 producer identity-bind handoff

Owner of the prior defect: Lane 2
Consumer: Lane 2A
This is a specialist handoff. It is not a Lane 1 assignment. It is not
integration approval. It does not authorize PAPER POST, operational
PostgreSQL, or LIVE.

## Certified sources consumed

- Lane 2 producer: `50ee3356aab3a918215538584b3b172751827158` /
  `d79fd7d6392375af7b5bb59b0ed4a8ef513ef9b9`
  verifier `e2b4d817-1aea-4f00-bec8-394c9101c3fb`
  verdict `INDEPENDENT_EXACT_TREE_PASS`
- Lane 4A v7: `b1785bfc851c13638013af5d8aac5573b48398d0` /
  `a2afbf4fc17d930f05028082a5253b474e59628d`
  verifier `82b3c1b9-9617-49af-a465-b3d7ec89b15b`

Historical certified producer `dc776a96` remains the prior pin. That
tree still required Lane 2 `identities(order)` equality and is no
longer the consumed producer.

## Bind result

Certified `50ee335` `_require_authenticated_observation` accepts the
existing Lane 4A v7 stored broker identity when durable writer evidence
proves the binding. Combined parse succeeds. Producer persist writes
nested and child receipts. Lane 2A did not rewrite stored identities.

The remaining combined blocker is Lane 4 bracket coverage, not the
producer identity bind. See
`docs/lane2a/LANE4_BRACKET_COVERAGE_HANDOFF.md`.

Historical `client_<24 hex>` broker ids remain rejected. Caller aliases
remain rejected. UNKNOWN resubmission remains denied.

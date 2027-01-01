# Lane 2A → Lane 2 producer identity-bind handoff

Owner of the prior defect: Lane 2
Consumer: Lane 2A
This is a specialist handoff. It is not a Lane 1 assignment. It is not
integration approval. It does not authorize PAPER POST, operational
PostgreSQL, or LIVE.

## Certified sources consumed

- Lane 2 producer: `63d0f19f49c4ec0162b9642cefa58944501da8ed` /
  `64f8b83a1a00d212d6e0e520212e5dbf9f708f19`
  verifier `eab75e32-5017-4573-8880-a98cdd90b9ca`
  verdict `INDEPENDENT_EXACT_TREE_PASS`
- Prior stored-admission producer:
  `50ee3356aab3a918215538584b3b172751827158` /
  `d79fd7d6392375af7b5bb59b0ed4a8ef513ef9b9`
  verifier `e2b4d817-1aea-4f00-bec8-394c9101c3fb`
- Lane 4A v8: `b63e6981834bf96cbd8f38b5e9c8aff73ae3fb20` /
  `bae54a0839b13f21490ebf4f4bdec9c87aaa22ae`

Lane 2 identity producer named by the v8 packet:
`535386e7a420d5758b02f67028e8a23ee8b659f0` /
`4b6f25c602a80eda3b60b7204b828203109da60b`

## Identity reconciliation

v8 new admissions mint `lane2` plus the original STATSEDGE instruction
identity. Lane 2A supplies that original instruction id, STATSEDGE
track, and source content digest. The stored v8 broker id matches
`identities(order)` for that original instruction.

`535386e7` persist still requires the stored broker id to equal
`lane2.broker_client_order_id.1` of the supplied order. That path can
accept a v8 new admission after the Lane 2A field wiring. It cannot
recover a historical v7 `lane2` plus 32-hex row.

`50ee335` persist accepts `identities(order)` equality when it holds, and
otherwise binds a stored admission only after durable writer proof. A
`lane2` prefix is not sufficient. Historical `client_` writer tokens are
refused.

`63d0f19` preserves that stored-admission bind. Producer source differs
from `50ee335` only in the module docstring. Close blob is now
`420c6b68af97f677d1a0c666c77aa9b59a9722e6`, matching certified
close-capacity.7. `63d0f19` is the latest independently certified
producer compatible with both v8 new admissions and historical stored
rows.

Lane 2A did not rewrite stored identities, create a second admission, or
mint a replacement submission identity.

DIRECT_AAPL defaults plus stored `intent_id` still produce a different
broker id from the stored v8 identity. That mismatch is reproduced.

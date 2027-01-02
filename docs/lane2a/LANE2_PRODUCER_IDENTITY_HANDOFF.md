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
- Lane 4 close-capacity.7: `70e010a2ca2e1f8d01701b1ac2b9e372d9a53a77` /
  `19dba9a4bea1ee8cacda9c989d2299544d259b10`
  verifier `fc072e00-946c-414d-83cc-ad76766fed17`

Lane 2A did not edit Lane 2 source. Older producers were not consumed.

## Combined consumer result

Authenticated stored-admission identity binding remains the producer
contract. Original STATSEDGE instruction id, source digest, and track
are preserved. Authoritative broker client identity matches the durable
admission. DIRECT_AAPL defaults plus stored `intent_id` still produce a
different broker id and are reproduced as a mismatch.

The consumer calls `persist_authenticated_broker_receipts`. It does not
enter `authenticated_close_capacity_producer()`. Combined isolated
acceptance used certified `serialize_bracket` and default-denied
`dispatch_paper_order`.

## Remaining genuine dependencies

- Independent exact-tree verification of the Lane 2A successor
- Production protective routes remain disabled

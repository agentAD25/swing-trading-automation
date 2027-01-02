# Lane 2A → Lane 4 bracket coverage handoff

Owner: Lane 4
Consumer: Lane 2A
This is a specialist handoff. It is not a Lane 1 assignment. It is not
integration approval. It does not authorize PAPER POST, operational
PostgreSQL, or LIVE.

## Certified sources

- Independently certified Lane 4 close-capacity.7:
  `70e010a2ca2e1f8d01701b1ac2b9e372d9a53a77` /
  `19dba9a4bea1ee8cacda9c989d2299544d259b10`
  close blob `420c6b68af97f677d1a0c666c77aa9b59a9722e6`
  writer blob `fd70733ce925f45e12df45fb2daea26f14adff9a`
  verifier `fc072e00-946c-414d-83cc-ad76766fed17`
  `INDEPENDENT_EXACT_TREE_PASS`
- Earlier certified executable parent:
  `24b2b7fafe19b20f49a6dff450ab9236dfc3b87f` /
  `9c9886a75f37a5f4498b3d0330a34f4d8da67ba3`
  verifier `25d435fb-5bcd-4492-bde6-ec79f66084c8`
  The earlier PASS does not transfer. `70e010a` is a docs-only
  descendant with identical close and writer blobs and its own
  independent PASS.
- Lane 2 producer: `63d0f19f49c4ec0162b9642cefa58944501da8ed` /
  `64f8b83a1a00d212d6e0e520212e5dbf9f708f19`
  verifier `eab75e32-5017-4573-8880-a98cdd90b9ca`
- Lane 4A v8: `b63e6981834bf96cbd8f38b5e9c8aff73ae3fb20` /
  `bae54a0839b13f21490ebf4f4bdec9c87aaa22ae`

Lane 2A did not edit Lane 4 source. Superseded close-capacity.5 and .6
reservation semantics were not consumed.

## Combined consumer result

Isolated consume of certified producer receipts persists nested
`bracket` receipts with empty coverage group. Verified sibling
reservations share the authenticated parent broker order ID. Two
quantity-one protective siblings reserve total exposure of one.
Independent or forged full-size SELL reservations cannot share coverage.
A separate verified close is refused while protective reservations
remain outstanding.

Lane 2A binds the certified Lane 4 writer before loading
close-capacity.7 so market SELL close intents use writer blob
`fd70733c` rather than the older canonical writer on this branch.

## Remaining genuine dependencies

- Independent exact-tree verification of the Lane 2A successor
- Lane 3 strict-mypy correction remains a separate owner dependency
- Production close-capacity policy remains denied

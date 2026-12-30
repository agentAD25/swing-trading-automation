# Lane 3A approval assurance model

Status: branch-local security contract. Not an accepted ADR.

## What email can prove

A structured reply can prove that the sender possessed:

- the outstanding `REQUEST_ID`
- the source instruction identity
- the source content digest
- the completion revision
- the one-time nonce
- the HMAC approval token
- the campaign identity
- the unexpired request window

Those bindings prevent a quoted or replayed approval from authorizing a
different request. They do **not** independently prove Operator identity.

## What email cannot prove

- The `From` header is not Operator identity.
- MIME `Authentication-Results` are claims. The existing Lane 3 assessor
  keeps `trusted_receiver=False` because message bytes cannot prove the
  receiving server.
- A shared nonce transmitted in the approval-request email is not strong
  independent proof of Operator identity. Anyone who received or intercepted
  that message can copy the nonce.

## Economic authorization

A valid reply may complete trade economics and record `APPROVED` as a
candidate decision. Economic handoff additionally requires attended
confirmation bound to:

- request ID
- source instruction identity
- content digest
- completion revision
- approved economic-field digest
- expiration
- replay-resistant confirmation identity

If the approved economic fields differ from the confirmed revision, a new
valid approval is required.

## Transport

Current Gmail custody remains `swing-trading/lane3/gmail/dev/refresh-token`
with `gmail.readonly`. Lane 3A does not add a competing OAuth client,
poller, or credential store. The fail-closed Gmail adapter refuses send and
reply intake until a separate Operator grant exists.

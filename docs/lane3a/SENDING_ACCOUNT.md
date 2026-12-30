# Lane 3A sending-account recommendation

The Operator configured the same mailbox for approval receipt and reply
intake. The sending account is still unconfirmed. This note does not invent
that identity.

## Same-mailbox workflow

One Gmail account can serve as sender, recipient, and reply mailbox if all of
the following hold:

- The outbound request has a stable `Message-ID` derived from the logical
  outgoing identity.
- Intake ignores `SENT`-only copies of the original request.
- A candidate reply must carry `In-Reply-To` or `References` matching that
  `Message-ID`.
- The original request body is never treated as an Operator approval.
- Quoted historical approval text is rejected.
- Reply `From` is not trusted by itself; intake attestation and the approval
  token remain required.
- Duplicate provider ids and duplicate reply ids are idempotent or rejected.
- The authenticated Gmail profile matches the confirmed sender.

Gmail stores the outbound request in Sent and the Operator reply in Inbox.
Those are different message identities even when the mailbox is the same.

## Separate accounts

Separate sending and receiving accounts are not required for correctness if
the checks above are enforced. A separate sender is optional, not
indispensable.

## Remaining identity gap

Commissioning still requires the Operator to confirm the authenticated
sending account. Until that confirmation, send remains fail-closed.

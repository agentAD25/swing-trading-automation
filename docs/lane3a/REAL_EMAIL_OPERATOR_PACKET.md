# Lane 3A real email round-trip — Operator setup packet

Classification: `LANE3A_REAL_EMAIL_ROUNDTRIP_OPERATOR_SETUP_REQUIRED`

Offline engineering does not authorize Gmail send, a new reply selector,
or real mailbox identities.

## One Operator action

Provide all of the following together:

1. Approval recipient address
2. Monitored reply address, if different
3. Approved outbound transport/account:
   - dedicated Gmail send scope, or
   - separately configured outbound provider, or
   - an already permitted mail integration if one exists
4. Whether a separate inbound reply selector/label is authorized
5. Local credential custody confirmation (no secrets in chat or Git)

## Local setup after that decision

1. Keep production Gmail checkout unchanged until a separate deploy decision.
2. Configure ignored local recipient/reply values.
3. Keep `TRADE_COMPLETION_EMAIL_WORKFLOW_ENABLED=False` until commissioning.
4. Perform one attended send, one Operator reply, one authenticated ingest,
   one replay of the same reply, and zero broker orders.

Do not claim real email acceptance from mock SMTP or Gmail responses.
Do not create a standing polling task without accepted deployment authority.

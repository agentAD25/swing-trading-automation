# Lane 3A real email round-trip — Operator setup packet

Classification: `LANE3A_REAL_EMAIL_OPERATOR_SETUP_REQUIRED`

Offline engineering does not authorize Gmail send, a new reply selector,
or real mailbox identities.

## One Operator action

Provide all of the following together:

1. Required approval recipient address
2. Required monitored reply address
3. Proposed outbound transport/account
4. Exact OAuth scope or provider permission needed
5. Credential custody method
6. Exact authorized source SHA/tree (filled after independent verification)
7. One bounded Windows-local acceptance procedure

Current smallest separately authorized design, if later granted:

- Outbound: dedicated Gmail send permission, not the production
  `gmail.readonly` StatsEdge poller
- Inbound: separate reply selector/checkpoint/budget
- Custody: existing Windows Credential Manager architecture; no secrets in Git
- Feature gate remains false until commissioning
- Zero broker orders during the email acceptance test

## Local setup after that decision

1. Keep production Gmail checkout unchanged until a separate deploy decision.
2. Configure ignored local recipient/reply values.
3. Keep `TRADE_COMPLETION_EMAIL_WORKFLOW_ENABLED=False` until commissioning.
4. Perform one attended send, one Operator reply, one authenticated ingest,
   one replay of the same reply, and zero broker orders.

Do not claim real email acceptance from mock SMTP or Gmail responses.
Do not create a standing polling task without accepted deployment authority.

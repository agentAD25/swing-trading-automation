# Lane 2 canonical credential inventory

This inventory contains names only. It does not contain secret values.
Existing credential-store entries are not renamed by this document.

| Canonical name | Purpose | Custody | Runtime access | Historical aliases |
| --- | --- | --- | --- | --- |
| Alpaca PAPER Signing Key Passphrase | Unlock the encrypted private signing key | Operator; future target `swing-trading/lane2/alpaca/paper/signing-passphrase` | Root passphrase stays operator-controlled | Campaign signing passphrase |
| Alpaca PAPER Private Signing Key | Root signatures | `%LOCALAPPDATA%\swing-trading\lane2\alpaca-campaign-signing\private-key.pem` | Runtime must not receive unrestricted root authority | `private-key.pem` |
| Alpaca PAPER API Key ID | PAPER API authentication | `swing-trading/lane2/alpaca/paper/key-id` | Runtime CredRead of this target only | `PAPER_KEY_ID_TARGET` |
| Alpaca PAPER API Secret | PAPER API authentication | `swing-trading/lane2/alpaca/paper/secret` | Runtime CredRead of this target only | `PAPER_SECRET_TARGET` |
| PostgreSQL Cluster Administrator Password | Cluster administration | Operator attended custody | Denied to runtime | postgres password |
| PostgreSQL Migrator Password | Schema migration | Operator attended custody | Denied to runtime | migrator password |
| PostgreSQL Application Runtime Password | `swingtrade_app` authentication | Attended prompt today; future `swing-trading/lane2/postgres/app-runtime` | Application role only | Application-role password |
| Gmail OAuth Credentials | Lane 3 Gmail read | Lane 3 custody | Lane 2 does not read | Gmail grant key |
| Lane 3 Handoff Authentication Key | Authenticate handoff publication | Lane 3 custody | Lane 2 does not read | grant-key |

Rotation of a previously exposed valid credential remains an attended
Operator procedure. Unattended rotation is denied.

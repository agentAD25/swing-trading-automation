# Lane 2 canonical credential inventory

This inventory contains names only. It does not contain secret values.
Existing credential-store targets are not renamed by this document.

| Canonical name | Account | Purpose | Custody | Runtime access | Historical aliases |
| --- | --- | --- | --- | --- | --- |
| RSA Signing Key Password | | Unlock the encrypted RSA private signing key | Operator; enrollment target `swing-trading/lane2/alpaca/paper/signing-passphrase` | Root password stays operator-controlled | Campaign signing passphrase; Signing-key passphrase; Private-key passphrase; Alpaca PAPER Signing Key Passphrase |
| Alpaca PAPER Private Signing Key | | Root signatures | `%LOCALAPPDATA%\swing-trading\lane2\alpaca-campaign-signing\private-key.pem` | Runtime must not receive unrestricted root authority | `private-key.pem` |
| Alpaca PAPER API Key ID | | PAPER API authentication | `swing-trading/lane2/alpaca/paper/key-id` | Runtime CredRead of this target only | `PAPER_KEY_ID_TARGET` |
| Alpaca PAPER API Secret | | PAPER API authentication | `swing-trading/lane2/alpaca/paper/secret` | Runtime CredRead of this target only | `PAPER_SECRET_TARGET` |
| PostgreSQL Cluster Admin Password | `swingtrade_cluster_admin` | Cluster administration | Operator attended custody | Denied to runtime | Cluster admin password; PostgreSQL superuser password |
| PostgreSQL Migrator Password | `swingtrade_migrator` | Schema migration | Operator attended custody | Denied to runtime | Migration password; Migrator password |
| PostgreSQL App Password | `swingtrade_app` | Application-role authentication | One-time enrollment | Application role only | Application-role password; Application runtime password; Runtime password; PostgreSQL Application Runtime Password |
| Windows Admin Password | | Windows authentication or elevation | Operator Windows account | Denied to runtime | PowerShell admin password; Lane 2 Win Admin |
| Gmail OAuth Credentials | | Lane 3 Gmail read | Lane 3 custody | Lane 2 does not read | Gmail grant key |
| Lane 3 Handoff Authentication Key | | Authenticate handoff publication | Lane 3 custody | Lane 2 does not read | grant-key |

Passwords for separate accounts are not assumed to be identical.

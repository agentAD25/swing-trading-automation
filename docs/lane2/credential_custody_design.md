# Credential custody and delegated signer design

Root signing authority stays operator-controlled.
The unattended runtime receives only a bounded delegated signer.

## Evaluated mechanisms

| Mechanism | Fit | Limit |
| --- | --- | --- |
| Windows CNG non-exportable keys | Preferred for a later service identity | Requires a chosen runtime identity and key ACL |
| Current-user DPAPI | Compatible with this workstation today | Interactive-user DPAPI does not prove a different service identity can unprotect |
| Windows Credential Manager | Already holds Alpaca PAPER API Key ID and Alpaca PAPER API Secret | Signing-password target is absent; targets are not renamed |

## Current implementation

- Replacement root: encrypted PKCS#8 under operator custody
- Delegated signer: current-user DPAPI blob
- PostgreSQL App Password: current-user DPAPI blob
- Enrollment records the Windows SID
- Runtime refuses custody reads from a different SID
- Unattended runtime does not receive unrestricted root signing authority

A scheduled task or service must run as the enrolled identity, or custody
must be re-enrolled for that identity. Interactive success is not unattended
proof.

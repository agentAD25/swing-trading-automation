# Gmail seven-day renewal and persistent poll runbook

Do not run production `renew-7d`, `poll-once`, or Google Console Publish
until Lane 1 has integrated the independently verified PR #115 source and
the Operator has issued `OPERATOR_LANE3_READONLY_GRANT_RENEWAL_7D_AUTHORIZED`.
This document does not issue that decision. It does not authorize `LIVE`.

Python:

`C:\Users\AlphaDrip\AppData\Local\Programs\Python\Python313\python.exe`

From `production_runtime_paths()`:

- `%USERPROFILE%\AppData\Local\swing-trading\lane3\gmail\standing-grant.json`
- `%USERPROFILE%\AppData\Local\swing-trading\lane3\gmail\grant-key.bin`
- `%USERPROFILE%\AppData\Local\swing-trading\lane3\gmail\public-authorization-renewal.json`
- `%USERPROFILE%\AppData\Local\swing-trading\lane3\gmail\health.json`
- `%USERPROFILE%\AppData\Local\swing-trading\lane3\gmail\runtime.lock`
- `%USERPROFILE%\AppData\Local\swing-trading\lane3\gmail\GMAIL-READONLY-SIGNAL-DISCOVERY-20261114-R1\`

## Google OAuth production-readiness (Operator Console only)

Facts from first-party Google pages, accessed 2026-12-07:

1. External + Testing refresh tokens expire in 7 days when the app requests
   scopes other than identity.
   Source: https://developers.google.com/identity/protocols/oauth2
2. `https://www.googleapis.com/auth/gmail.readonly` is a restricted Gmail
   scope. Source: https://developers.google.com/workspace/gmail/api/auth/scopes
3. Personal-use apps (not shared, or fewer than 100 people known to you)
   need not complete restricted-scope verification. Users may see the
   unverified-app screen. A 100-account cap applies.
   Sources: https://developers.google.com/identity/protocols/oauth2/policies
   and https://developers.google.com/identity/protocols/oauth2/production-readiness/restricted-scope-verification
4. Desktop apps keep using the installed Desktop client. Refresh tokens are
   always returned for installed applications.
   Source: https://developers.google.com/identity/protocols/oauth2/native-app

Decision for this private Operator-controlled app:

- Keep project `swing-trading-gmail-dev` and the existing Desktop client.
  Do not create another client or project.
- Personal-use exception applies. Restricted-scope verification is not
  required while the Operator is the only user.
- Publishing to **In production** is the documented way to stop the Testing
  7-day refresh expiry. Do not claim permanent refresh-token validity.
  Google may still revoke for unused-six-months, password change with Gmail
  scopes, user revoke, or the 100-token-per-client limit.
- After Publish, perform one attended consent only if runtime reports
  `GMAIL_OAUTH_REFRESH_REVOKED`. Do not mint a new refresh token unless
  Google invalidates the stored one.
- Security: In production the client can theoretically be used by any
  Google account, subject to the unverified warning and 100-user cap. Do
  not share `desktop-client.json`. Tokens stay in Windows Credential
  Manager. Message bodies are not retained.

Exact Console actions, only when the Operator is ready:

1. Open https://console.cloud.google.com/auth/audience
2. Select project `swing-trading-gmail-dev`.
3. Confirm User type External, Desktop client unchanged, scope
   `gmail.readonly`, and the approved account.
4. Click **Publish app**. Confirm. Do not add extra scopes.
5. Do not start a verification submission unless Google requires it after
   Publish. Personal use may continue through the unverified screen.

## Consolidated attended sequence (after source integration)

Use one sitting. Do not run these against unintegrated specialist source.

### 1. Confirm canonical source

From the repository root on canonical `main`:

```
git fetch origin main
git rev-parse HEAD
git rev-parse "HEAD^{tree}"
git merge-base --is-ancestor ceaeb7d2f957fd354e0a2ae8d50b4c7d61e3b265 origin/main
git rev-parse HEAD:src/swingtrade/group4_email/gmail_readonly_pilot.py
```

Record the independent verifier named in the integration packet. That
verifier is not `bc-86c8aa7d-aeed-487a-8de3-ec9e2bccaf3c` if the pilot
blob changed.

### 2. Private seven-day renewal

Only after `OPERATOR_LANE3_READONLY_GRANT_RENEWAL_7D_AUTHORIZED` names the
integrated commit.

```
set PYTHONPATH=src
set PYTHONUTF8=1
C:\Users\AlphaDrip\AppData\Local\Programs\Python\Python313\python.exe -m swingtrade.gmail_local_connect_setup renew-7d
```

Type `YES_RENEW_7D`, the printed `proposed_expires_at`, and the verifier
printed as `certified_source_verifier` (new `bc-` verifier when the blob
changed). Interrupted:

```
C:\Users\AlphaDrip\AppData\Local\Programs\Python\Python313\python.exe -m swingtrade.gmail_local_connect_setup recover-7d
```

Do not rewrite `grant-key.bin` or CredMan. Google login is not required
solely because the local window is renewed.

### 3. Public authorization proposal

File `%USERPROFILE%\AppData\Local\swing-trading\lane3\gmail\public-authorization-renewal.json`
must contain no mailbox, token, or key. Lane 1 copies mailbox HMAC,
selector, scope, custody, campaign, and the attended `not_before` /
`expires_at`, and names the independently verified source commit, tree,
and verifier from that proposal. Do not merge it automatically. Runtime
stays fail-closed until that record is canonical.

### 4. One attended read-only inventory

After steps 2 and 3 are both effective, from the repository root:

```
set PYTHONPATH=src
set PYTHONUTF8=1
C:\Users\AlphaDrip\AppData\Local\Programs\Python\Python313\python.exe -c "from swingtrade.gmail_local_connect import run_local_windows_readonly_runtime; print(run_local_windows_readonly_runtime())"
```

Expect at most ten messages, `NO_ORDER_SIGNAL_CANDIDATES`,
`economic_dispatch=False`, `order_intent=NONE`. Inspect remaining
token/GET budget first in that printout.

### 5. Recurring poll (after the inventory succeeds)

90-minute interval. Daily cap is 20 token attempts and 50 Gmail GETs.
A no-new-mail poll uses profile, labels, and list only for unseen ids.

```
schtasks /Create /TN "swing-trading-lane3-gmail-poll" /SC MINUTE /MO 90 /RL LIMITED /F /TR "C:\Users\AlphaDrip\AppData\Local\Programs\Python\Python313\python.exe -m swingtrade.gmail_local_connect poll-once"
```

Run the task from a working directory that is the repository root, with
`PYTHONPATH=src` and `PYTHONUTF8=1` in the task environment. The process
exits `GMAIL_PROVIDER_AUTHORIZATION_NOT_YET_EFFECTIVE` while the public
and private windows disagree or are expired. It never opens a browser.
`GMAIL_OAUTH_REFRESH_REVOKED` is written to `health.json` and printed as
the process code. Overlap is `GMAIL_PILOT_RUNTIME_BUSY`.

Do not enable the task before steps 2–4 succeed.

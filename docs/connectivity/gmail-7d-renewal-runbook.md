# Gmail renewal and persistent poll runbook

Do not run production `renew-7d` until Lane 1 has integrated this
renewal-binding correction. PR #115 is merged.
`OPERATOR_LANE3_READONLY_GRANT_RENEWAL_90D_AUTHORIZED` is already
effective. This document does not re-issue those decisions. Do not run
`poll-once`, Google Console Publish, or `schtasks` until the public JSON
amendment is canonical. This document does not authorize `LIVE`.

Python:

`C:\Users\AlphaDrip\AppData\Local\Programs\Python\Python313\python.exe`

Canonical repository working directory after integration:

`D:\swing-trading-automation`

From `production_runtime_paths()`:

- `%USERPROFILE%\AppData\Local\swing-trading\lane3\gmail\standing-grant.json`
- `%USERPROFILE%\AppData\Local\swing-trading\lane3\gmail\grant-key.bin`
- `%USERPROFILE%\AppData\Local\swing-trading\lane3\gmail\public-authorization-renewal.json`
- `%USERPROFILE%\AppData\Local\swing-trading\lane3\gmail\health.json`
- `%USERPROFILE%\AppData\Local\swing-trading\lane3\gmail\runtime.lock`
- `%USERPROFILE%\AppData\Local\swing-trading\lane3\gmail\GMAIL-READONLY-SIGNAL-DISCOVERY-20261114-R1\`

Local standing grant and Google OAuth refresh are independent. A local
window of 7 or 90 days does not change Google token lifetime. Google
Publish does not extend the local grant.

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
- After Publish, use the stored refresh token if it still works. Perform
  one attended consent only if runtime reports
  `GMAIL_OAUTH_REFRESH_REVOKED`.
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

## Local bounded recurring authorization

Public JSON keys are unchanged. The Operator chooses the window at
attended confirmation:

- `YES_RENEW_7D` plus the printed `proposed_expires_at_7d`
- `YES_RENEW_90D` plus the printed `proposed_expires_at_90d`

Prefer `YES_RENEW_90D` when source, mailbox HMAC, selector
`label:StatsEdgeSignals`, `gmail.readonly`, and CredMan custody have not
changed. That is one Operator confirmation and one public JSON
integration for up to 90 days. It is not self-issued beyond the typed
`expires_at`. Runtime stays fail-closed after that instant, on revoke,
or when the public and private records disagree. A later source-blob
change still requires a new `bc-` verifier and a public amendment.

## Consolidated attended sequence (after source integration)

Use one sitting. Do not run these against unintegrated specialist source.

### 1. Confirm canonical source

From `D:\swing-trading-automation` on canonical `main`:

```
git fetch origin main
git rev-parse HEAD
git rev-parse "HEAD^{tree}"
git merge-base --is-ancestor ceaeb7d2f957fd354e0a2ae8d50b4c7d61e3b265 origin/main
git rev-parse HEAD:src/swingtrade/group4_email/gmail_readonly_pilot.py
```

Record the independent verifier named in the integration packet. That
verifier is not `bc-86c8aa7d-aeed-487a-8de3-ec9e2bccaf3c` if the pilot
blob changed. Enter the independent UUID or its public `bc-UUID` form
at `certified_source_verifier`. The command stores the `bc-UUID` form
and binds to the blob-introducing certified ancestor, not current HEAD.

### 2. Private renewal

Only after the already-effective
`OPERATOR_LANE3_READONLY_GRANT_RENEWAL_90D_AUTHORIZED` decision, or a
later `OPERATOR_LANE3_READONLY_GRANT_RENEWAL_7D_AUTHORIZED` decision.

```
cd /d D:\swing-trading-automation
set PYTHONPATH=src
set PYTHONUTF8=1
C:\Users\AlphaDrip\AppData\Local\Programs\Python\Python313\python.exe -m swingtrade.gmail_local_connect_setup renew-7d
```

Type `YES_RENEW_90D` (preferred) or `YES_RENEW_7D`, the matching printed
`proposed_expires_at_90d` or `proposed_expires_at_7d`, and
`certified_source_verifier`. For source `bbc11ad`, that verifier is
`0eaab87d-5ba1-4194-9e35-63da807c0299` or
`bc-0eaab87d-5ba1-4194-9e35-63da807c0299`. Interrupted:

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

### 4. Confirm effectiveness and one attended inventory

After steps 2 and 3 are both effective, from `D:\swing-trading-automation`:

```
set PYTHONPATH=src
set PYTHONUTF8=1
C:\Users\AlphaDrip\AppData\Local\Programs\Python\Python313\python.exe -c "from swingtrade.gmail_local_connect import run_local_windows_readonly_runtime; print(run_local_windows_readonly_runtime())"
```

Expect `GMAIL_READONLY_SIGNAL_DISCOVERY_CONNECTED`,
`NO_ORDER_SIGNAL_CANDIDATES`, `economic_dispatch=False`,
`order_intent=NONE`. Inspect remaining token/GET budget in that printout.

### 5. Repeat poll (idempotency)

```
C:\Users\AlphaDrip\AppData\Local\Programs\Python\Python313\python.exe -m swingtrade.gmail_local_connect poll-once
echo %ERRORLEVEL%
```

Expect stdout `GMAIL_READONLY_POLL_COMPLETE` and process exit `0`.
`health.json` should show skipped previously completed ids, no new
duplicate candidates, and `GMAIL_IDEMPOTENT_REPLAY_PASS` when no new
mail arrived. A second successful run does not GET completed bodies.

### 6. Four-hour scheduled poll (after steps 4–5 pass)

Daily cap is 20 token attempts and 50 Gmail GETs. Six four-hour polls
use about 18 baseline GETs (profile, labels, list), leaving capacity for
message retrieval. Remaining GETs below 3 defer with
`GMAIL_PILOT_BUDGET_INSUFFICIENT` and exit `1`. Authorization failures
print the code and exit `1`. Overlap is `GMAIL_PILOT_RUNTIME_BUSY`.
The task never opens a browser. CredMan requires the Operator to be
logged on after reboot.

Print the command, then create the task only after authorization is
effective:

```
cd /d D:\swing-trading-automation
set PYTHONPATH=src
set PYTHONUTF8=1
C:\Users\AlphaDrip\AppData\Local\Programs\Python\Python313\python.exe -c "from pathlib import Path; from swingtrade.gmail_local_connect import windows_poll_scheduler_command; print(windows_poll_scheduler_command(Path.cwd()))"
```

Run the printed `schtasks /Create ...` command. Do not enable it before
steps 2–5 succeed. `poll-once` stays fail-closed with
`GMAIL_PROVIDER_AUTHORIZATION_NOT_YET_EFFECTIVE` while the public and
private windows disagree or are expired.

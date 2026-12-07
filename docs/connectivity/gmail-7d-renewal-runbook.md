# Gmail seven-day renewal runbook

Offline preparation only until Lane 1 integrates the remediation and the
Operator issues `OPERATOR_LANE3_READONLY_GRANT_RENEWAL_7D_AUTHORIZED`.
This document does not issue that decision. It does not authorize a Google
call, a private-grant replacement before that decision, or `LIVE`.

Entry points implemented by `src/swingtrade/gmail_local_connect_setup.py`:

- `python -m swingtrade.gmail_local_connect_setup renew-7d`
- `python -m swingtrade.gmail_local_connect_setup recover-7d`

Attended Windows paths from `production_runtime_paths()`:

- `%USERPROFILE%\AppData\Local\swing-trading\lane3\gmail\standing-grant.json`
- `%USERPROFILE%\AppData\Local\swing-trading\lane3\gmail\grant-key.bin`
- `%USERPROFILE%\AppData\Local\swing-trading\lane3\gmail\public-authorization-renewal.json`
- `%USERPROFILE%\AppData\Local\swing-trading\lane3\gmail\GMAIL-READONLY-SIGNAL-DISCOVERY-20261114-R1\`

Python used in prior attended runs:

`C:\Users\AlphaDrip\AppData\Local\Programs\Python\Python313\python.exe`

## A. Offline preparation

Do not run `renew-7d` or `recover-7d` against production files in this
section.

1. Stay on independently verified remediation source after it is canonical.
2. Confirm certified Gmail source `ceaeb7d2f957fd354e0a2ae8d50b4c7d61e3b265`
   remains an ancestor of `origin/main`.
3. Confirm `HEAD:src/swingtrade/group4_email/gmail_readonly_pilot.py` equals
   `origin/main:src/swingtrade/group4_email/gmail_readonly_pilot.py` and equals
   the certified source blob.
4. Confirm `docs/connectivity/gmail-standing-authorization.json` on
   `origin/main` still names that certified commit, tree, and verifier.
5. Do not rewrite `grant-key.bin`, CredMan, or the sealed budget.

## B. After canonical integration of this remediation

Still do not run `renew-7d` until
`OPERATOR_LANE3_READONLY_GRANT_RENEWAL_7D_AUTHORIZED` names the integrated
commit and the attended start time.

Connectivity remains fail-closed while the public JSON window is expired.

## C. Attended private renewal after exact Operator authorization

Required confirmation strings:

- `YES_RENEW_7D`
- the printed `proposed_expires_at` value, which must equal attended `now + 7*86400`
- the certified source verifier currently named in the public JSON

From the repository root on canonical `main`:

```
set PYTHONPATH=src
set PYTHONUTF8=1
C:\Users\AlphaDrip\AppData\Local\Programs\Python\Python313\python.exe -m swingtrade.gmail_local_connect_setup renew-7d
```

Interrupted renewal:

```
C:\Users\AlphaDrip\AppData\Local\Programs\Python\Python313\python.exe -m swingtrade.gmail_local_connect_setup recover-7d
```

Recovery codes:

- `GMAIL_RENEWAL_NOT_IN_PROGRESS`
- `GMAIL_RENEWAL_INCOMPLETE_DISCARDED`
- `GMAIL_RENEWAL_ORIGINAL_PRESERVED`
- `GMAIL_LOCAL_GRANT_RENEWAL_STAGED`

Expected staging success line: `GMAIL_LOCAL_GRANT_RENEWAL_STAGED`.
Provider access remains unauthorized until matching public JSON is canonical.
Google login is not required solely because the local window is renewed.
Google External/Testing refresh expiry is a separate `invalid_grant` path.

## D. Public authorization integration

The local file `public-authorization-renewal.json` is a proposal. It must
contain no mailbox address, token, or key. Lane 1 integrates a matching
`docs/connectivity/gmail-standing-authorization.json` that keeps the certified
source commit, tree, verifier, mailbox HMAC, selector, scope, custody, and
campaign, and copies only the attended `not_before` / `expires_at` values.
Do not merge that public window automatically.

## E. Authorized Gmail provider validation

Only after C and D are both effective: one attended
`run_local_windows_readonly_runtime` of at most ten messages, with budget
inspection first. Expect `economic_dispatch=False` and `order_intent=NONE`.
That step is not authorized by this remediation candidate.

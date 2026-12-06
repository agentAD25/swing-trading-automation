# OAuth testing refresh-token lifetime

This note is public documentation. It does not contain a mailbox, token, or
secret. It authorizes no Google call and no unattended polling.

## Facts

- The Google application used for the read-only campaign is External /
  Testing.
- First-party Google OAuth documentation states that a project whose OAuth
  consent screen is configured for an external user type and a publishing
  status of Testing issues a refresh token that expires in seven days.
  Source: Google Identity Platform, "OAuth 2.0" token expiration notes,
  `https://developers.google.com/identity/protocols/oauth2#expiration`,
  accessed 2026-12-06.
- Access tokens remain short-lived (typically one hour) and are not stored.
- The Operator standing grant `GMAIL-READONLY-SIGNAL-DISCOVERY-20261114-R1`
  currently expires 2026-12-07 11:37:07 America/New_York. That one-day
  grant is shorter than Google's seven-day Testing refresh lifetime.
- After either clock expires, attended reauthorization is required. The
  local grant, grant key, and sealed request budget must not be reset as a
  side effect of testing.

## Restart-safe repeated ingestion (not started)

`acquire_readonly_messages` already accepts `seen_provider_ids`,
`not_before_ms`, and an `IngestionLedger`. Those are the bounded hooks for
a later attended restart. Unattended polling is not authorized while the
one-day grant is expired or inactive.

## Reauthorization requirements

1. Keep the existing sealed budget counters. Do not re-seed them.
2. Keep the existing HMAC mailbox grant unless the Operator issues a new
   public authorization that names a new independently verified source
   commit.
3. If the Gmail pilot blob changes, the public authorization must name the
   new source before the next live run. Changing the blob without that
   amendment fails closed at the canonical grant gate.
4. Google Testing refresh expiry still requires a fresh attended consent
   about every seven days until the application is published.

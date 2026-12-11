# Auth0 setup

How to configure an Auth0 tenant for the portal. Do this once per environment
(local development, staging, production). Each environment gets its own tenant
or, at minimum, its own applications and URLs.

Auth0 dashboard labels change over time; if a menu name below has moved, search
the dashboard for the setting name.

## What Auth0 does and what the app does

| Auth0 | This app |
|---|---|
| Sign-in page, passwords, password reset | Never sees a password |
| MFA enrollment and challenges | Requires a valid Auth0 token on every API call |
| Brute-force and breached-password protection | Maps the token subject to one jurisdiction and role |
| Blocks deactivated accounts at sign-in | Refuses deactivated accounts on the next API request |

## 1. Create the tenant

Sign up at auth0.com and create a tenant (a US region for US government data).
The Free plan is enough for development. Before the external pilot, see
[MFA and pricing](#7-mfa-and-pricing).

## 2. API (the FastAPI backend)

*Applications → APIs → Create API*

- **Name:** `Vendors First AP API`
- **Identifier:** `https://api.vendorsfirst.local` for local use, or a URL you
  own for real environments. It is the token audience; it is never fetched.
- **Signing algorithm:** RS256
- In the API's settings:
  - **Maximum access token lifetime:** 900 seconds (short-lived; the Next.js
    server refreshes it).
  - **Allow Offline Access:** on (needed for refresh tokens).

Put the identifier in **both** `backend/.env` (`AUTH0_AUDIENCE`) and
`frontend-ap-site/.env.local` (`AUTH0_AUDIENCE`).

## 3. Web application (the Next.js portal)

*Applications → Applications → Create Application → Regular Web Application*

- **Name:** `AP Portal`
- **Allowed Callback URLs:** `http://localhost:3000/auth/callback`
- **Allowed Logout URLs:** `http://localhost:3000`
- **Allowed Web Origins:** `http://localhost:3000`
- *Advanced settings → Grant Types:* Authorization Code and Refresh Token only.
- *Refresh Token Rotation:* on. *Refresh token expiration:* absolute 86400
  seconds (24 hours), inactivity 3600 seconds (1 hour).

For a deployed environment, replace `http://localhost:3000` with its HTTPS URL.

Copy **Domain**, **Client ID**, and **Client Secret** into
`frontend-ap-site/.env.local`. Generate `AUTH0_SECRET` with `openssl rand -hex 32`.

## 4. Sign-in connection: no public sign-up

*Authentication → Database → Username-Password-Authentication*

- **Disable Sign Ups:** on. Users only arrive by invitation.
- *Applications* tab: enable `AP Portal` (and the management application below).
- *Password Policy:* "Good" or stricter.

*Authentication → Social*: turn off every social connection (Google is on by
default) for `AP Portal`. Someone signing in with Google would be refused by the
backend anyway, since they have no membership, but there is no reason to offer it.

## 5. Management application (invitations, deactivation)

*Applications → Applications → Create Application → Machine to Machine*

- **Name:** `AP Portal user management`
- Authorize it for **Auth0 Management API** with exactly these permissions:
  `read:users`, `create:users`, `update:users`, `delete:users`,
  `create:user_tickets`.

Copy its **Client ID** and **Client Secret** into `backend/.env`
(`AUTH0_MGMT_CLIENT_ID`, `AUTH0_MGMT_CLIENT_SECRET`), and set `AUTH0_DOMAIN`.
These credentials can create and delete accounts: keep them only in the
backend's protected configuration.

## 6. Session limits

*Settings → Advanced → Login Session Management*

- **Inactivity timeout:** 60 minutes
- **Require log in after:** 1440 minutes (24 hours)

The portal applies the same limits to its own session cookie
(`src/lib/auth0.ts`), so either side ending the session signs the user out.

## 7. MFA and pricing

*Security → Multi-factor Auth*

- Enable **WebAuthn with FIDO Security Keys** and/or **Passkeys** (the
  phishing-resistant options the proposal requires), plus **One-time Password**
  as a fallback.
- **Require Multi-factor Auth:** Always.

As of November 2026, Auth0's pricing page lists MFA in the Essentials plan
($35/month for up to 500 monthly active users) and above, not in Free. Check
what your tenant allows in the dashboard. Development can proceed without MFA;
**every account must have MFA before the external pilot**, so budget for the
upgrade.

## 8. Email

Invitation links are shown to the inviting Administrator, who sends them, so
invitations do not depend on Auth0 email. **Password reset** does: Auth0's
built-in email provider is for testing only. Before the pilot, configure a real
provider under *Branding → Email Provider*.

## 9. Sign-in failure logs

Wrong passwords, failed MFA, and blocked-account attempts happen inside Auth0
and appear in *Monitoring → Logs*. The portal's own `audit_events` table records
successful sign-ins and every refusal the backend makes (no membership,
deactivated, expired invitation, inactive jurisdiction, wrong role). Auth0 log
retention is short on lower plans; streaming Auth0 logs into long-term storage
is a paid feature and is not part of the first release.

## 10. First run

With both `.env` files filled in and both servers running (see the README):

```bash
.venv/bin/python -m backend.cli create-jurisdiction "Example County"
.venv/bin/python -m backend.cli activate-jurisdiction <id from above> --admin-email you@example.gov
```

Open the printed link, choose a password, sign in at `http://localhost:3000`,
and enroll MFA if it is enabled. You land on the dashboard as the
jurisdiction's first Administrator; invite everyone else from **Users**.

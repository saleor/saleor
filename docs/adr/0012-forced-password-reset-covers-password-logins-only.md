# Forced password reset covers password logins only; OIDC sessions belong to the identity provider

**Tags:** security, oidc, permissions

`staffForcePasswordReset` wipes a staff user's password, rotates their
`jwt_token_key` (which invalidates every Saleor-issued token) and emails a reset
link. It only accepts targets with a usable Saleor password. Users who sign in
through an external identity provider (OIDC) are rejected with `NO_PASSWORD`.
Signing them out, and resetting their credentials, is the identity provider's job.

The identity provider owns the credentials and the sessions. Saleor can't revoke
them, so anything Saleor does is partial at best:

- **Authorization flow** (`externalObtainAccessTokens`): rotating `jwt_token_key`
  kills the current Saleor token, but `externalRefresh` sends the provider's still-valid
  refresh token to the provider and gets new Saleor tokens. The user is back in
  without noticing.
- **Bearer mode** (the provider's access token sent straight to Saleor): Saleor
  issued nothing, so there is nothing to rotate. The token stays valid until it expires.
- **Running the password flow on an OIDC-only user** would email a reset link and
  *create* a password login that never existed. That widens access instead of
  cutting it.

Every major provider already has the real control: Google Workspace (reset
sign-in cookies, `users.signOut`), Microsoft Entra ("Revoke sessions") and Okta
(revoke all sessions with `oauthTokens=true`).

## Considered options

- **Rotate the key only for OIDC users (partial logout).** Rejected: the refresh
  path quietly undoes it, so an admin would believe the user is signed out when
  they are not.
- **Store a per-user "tokens invalid before" timestamp and reject any token
  (Saleor's or the provider's) issued earlier.** Rejected for now: it adds a check
  to the auth hot path and depends on the provider putting `iat` in its tokens,
  only to duplicate a control the provider already has.
- **Block every authentication path while the "password change required" flag is
  set.** Rejected: it would lock out users who have both a password and OIDC from
  their provider sign-in. The wiped password already blocks password login, so the flag only
  marks a pending reset.

## Consequences

- After the provider revokes a user's sessions, the Saleor access token already issued
  (authorization flow) stays valid until it expires. Its expiry is copied from the
  provider's ID token, usually about an hour. The next `externalRefresh` fails
  because the provider rejects the revoked refresh token.
- A user with both a Saleor password and OIDC gets the password flow. Their OIDC
  sign-in keeps working until it is revoked at the provider.

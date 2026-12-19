---
title: Identity provider
description: The login settings of PS Service, and how the bundled Authentik is configured.
---

PS Service accepts access tokens from any OpenID Connect (OIDC) provider. It finds the keys of the provider through OIDC
discovery and has no code for a specific provider. Every installation includes [Authentik](https://goauthentik.io/) as its
provider. To use another one, see [Use your own identity provider](../../install/identity-provider/).

## Settings

| Setting | Environment variable | Helm value | Required |
| --- | --- | --- | --- |
| [Issuer](#issuer) | `PS_AUTH_ISSUER` | `psService.auth.issuer` | Yes |
| [Audience](#audience) | `PS_AUTH_AUDIENCE` | `psService.auth.audience` | Yes |
| [Scopes](#scopes) | `PS_AUTH_SCOPES` | `psService.auth.scopes` | To log in with `ps-cli` |
| [Client ID](#client-id) | `PS_AUTH_CLI_CLIENT_ID` | `psService.auth.cliClientId` | No |

Without an issuer and an audience, PS Service does not start. The only exception is the local-test bypass
(`PS_SERVICE_LOCAL_TEST_BYPASS=true`), which is for a local evaluation and never for an instance that a network can reach.

### Issuer

The address of the OIDC provider. At startup, PS Service reads `<issuer>/.well-known/openid-configuration` to find the keys and
the signing algorithms. The provider must offer at least one asymmetric algorithm, such as `RS256`.

The `iss` claim of every token must be equal to this value, character for character.

### Audience

The identifier of PS Service at the provider. The `aud` claim of every token must match this value exactly.

### Scopes

The scopes that a client requests at login, separated by spaces or commas. PS Service publishes them as `scopes_supported` in
`/.well-known/oauth-protected-resource`, and `ps-cli` requests exactly those. PS Service does not use them to check a token.

If the value is empty, `ps-cli` requests no scope. Most providers refuse that, so `ps-cli auth login` fails.

### Client ID

The public client that `ps-cli` logs in as. PS Service publishes it as `ps_cli_client_id` in
`/.well-known/oauth-protected-resource`, so that a client can find it.

## The bundled Authentik

The chart configures Authentik with a blueprint, `charts/policy-system/files/authentik-blueprint.yaml`. The blueprint creates one
application and one OAuth2 provider, both for `ps-cli`. The deploy scripts set the four values, so you register nothing.

| Setting | Evaluator | Production |
| --- | --- | --- |
| Issuer | `https://<hostname>:30443/auth/application/o/ps-cli/` | `https://<hostname>/auth/application/o/ps-cli/` |
| Audience | `ps-cli` | `ps-cli` |
| Client ID | `ps-cli` | `ps-cli` |
| Scopes | `openid profile email offline_access` | `openid profile email offline_access` |

- The audience and the client ID are the same, because Authentik always uses the client ID as `aud`.
- `offline_access` gives `ps-cli` its refresh token. A provider that a blueprint creates has no scopes by default, so the
  blueprint lists all four.

### Grants and redirect URIs of the `ps-cli` provider

The client is public, so it has no client secret.

| Grant | Used by |
| --- | --- |
| `urn:ietf:params:oauth:grant-type:device_code` | `ps-cli auth login` |
| `authorization_code` | Claude and Claude Code |
| `refresh_token` | Both |

| Redirect URI | Match | Used by |
| --- | --- | --- |
| `https://claude.ai/api/mcp/auth_callback` | Exact | Claude connector |
| `^http://(localhost\|127\.0\.0\.1):[0-9]+/callback$` | Regular expression | Claude Code, on any port |

The redirect URIs contain no hostname, so they stay the same when you choose another hostname.

| Subject | Behaviour |
| --- | --- |
| Client for Claude | The connector must use the client ID `ps-cli`. A token of another client has another `aud`, and PS Service refuses it. |
| PKCE | Claude sends it (`S256`). Authentik does not require it for a public client. |
| Consent screen | Shown only when the client sends `prompt=consent` |
| Dynamic client registration | Off. Claude registers without credentials, and Authentik answers that with `401`. While it is off, Authentik publishes no `registration_endpoint`. |

### User name and owner

The `sub` claim is the user name in Authentik (`sub_mode: user_username`), not the hashed ID that Authentik uses by default.

| User | User name |
| --- | --- |
| Owner | The email address that was given to the deploy script |
| Invited user | Chosen by the user at registration |

The owner is an administrator of Authentik, and becomes the first [`SystemOwner`](#systemowner-bootstrap).

### SystemOwner bootstrap

| Subject | Behaviour |
| --- | --- |
| Identity of the owner | `psService.authzBootstrapOwner.subject` (the `sub`) and `psService.authzBootstrapOwner.issuer` (the `iss`). The deploy scripts set both in the first deployment, because the `sub` of the owner is known in advance. |
| When the role is given | With the first request that needs a role, when both claims match. This happens once. `ps-manage-access-roles` makes such a request when it lists the access roles. |
| Someone else asks first | They get nothing. PS Service records the attempt as `access_role.bootstrap_rejected`, and the owner can still get the role. |
| What the owner can do then | Everything that `SystemAdmin` can, such as inviting users. See [Access roles](../roles/). |

To separate the administrator of Authentik from the `SystemOwner`, change the roles later.

### Check the owner's identity

If the owner does not get the role, compare the claims of their access token with the two values above. `ps-cli` never prints an access
token, so request one from Authentik.

1. Request a code. `<issuer>` is the [issuer](#the-bundled-authentik) of your installation. On an evaluator, add
   `--cacert <path to ca.pem>` to every `curl` command.

   ```bash
   ISSUER=<issuer>
   DEVICE_ENDPOINT=$(curl -s "${ISSUER}.well-known/openid-configuration" | jq -r .device_authorization_endpoint)
   TOKEN_ENDPOINT=$(curl -s "${ISSUER}.well-known/openid-configuration" | jq -r .token_endpoint)
   curl -s -d client_id=ps-cli -d "scope=openid profile email" "$DEVICE_ENDPOINT"
   ```

2. Open the `verification_uri_complete` from the answer in a browser, and sign in with the owner's passkey.
3. Exchange the `device_code` from the answer for a token. If the code has expired, start again from step 1.

   ```bash
   ACCESS_TOKEN=$(curl -s -d client_id=ps-cli \
     -d grant_type=urn:ietf:params:oauth:grant-type:device_code \
     -d device_code=<device_code> "$TOKEN_ENDPOINT" | jq -r .access_token)
   ```

4. Read the claims. Both must be equal to the two values, character for character.

   ```bash
   echo "$ACCESS_TOKEN" | jq -R 'split(".")[1] | gsub("-";"+") | gsub("_";"/") | . + ("="*((4 - length % 4) % 4)) | @base64d | fromjson | {sub, iss}'
   ```

### Registration, login and recovery

All users have a passkey and no password.

| Flow | Slug | Steps |
| --- | --- | --- |
| Registration by invitation | `ps-invite-enrollment` | Check the invitation, ask for user name, name and email, create the user, register a passkey, log in, open `/enrolled` |
| Recovery | `ps-passkey-recovery` | Register a passkey, log in, open `/enrolled` |
| Login | `ps-login` | Ask for the user, refuse after too many failed attempts, check the passkey, log in |

Login:

- A passkey that the browser offers on the first page completes the login, without a second question. A user who types a user
  name and selects **Log in** is asked for the passkey.
- The passkey must verify the user, for example with a fingerprint or PIN.
- A user without a passkey is refused, also when an administrator has set a password. This includes the built-in user `akadmin`.
  Such a user needs a recovery link from an administrator.

Other settings of the blueprint:

- The flow `ps-login` is the login flow and the device-code flow of the brand, and `ps-passkey-recovery` is its recovery flow.
  Authentik cannot create a recovery link without a recovery flow.
- The flow `default-authentication-flow` of Authentik is not used, but it can still be opened at its own address.
- Custom CSS hides the links "Go back" and "Not you?", because the Ingress does not route their address
  (`/flows/-/cancel/`). The next time the blueprint is applied, it overwrites CSS that you changed in Authentik.

### Invitations

| Subject | Behaviour |
| --- | --- |
| Who can invite | `SystemAdmin` and `SystemOwner`, with the `invite-user` tool or the `ps-invite-user` skill |
| Result | `itoken`, the code, and `invite_url`, the link. Nobody gets an email. |
| Validity | The link works once and expires after 30 minutes |
| First use | Any request that opens the link uses it, including a link preview in a chat or mail program |
| Invalid link | An expired, used, unknown or missing code shows "This invitation link is no longer valid. Ask your administrator for a new invitation." No account is made. |
| Address of the API | `PS_AUTHENTIK_BASE_URL`. The public Ingress does not route it. |
| Address in the link | `PS_AUTHENTIK_PUBLIC_URL`, or `PS_AUTHENTIK_BASE_URL` if it is not set |
| Credentials | `PS_AUTHENTIK_API_TOKEN`. PS Service never uses a token of the caller. |

The chart generates the API token once, in the Secret `policy-system-authentik-api-token`, and gives it to Authentik as
`AUTHENTIK_BOOTSTRAP_TOKEN`. Authentik reads it on the first start only and never replaces it.

## HTTPS

`ps-cli` sends credentials only to an address that is `https://` or on the same computer. This applies to the issuer, the device
authorization endpoint and the token endpoint.

| Installation | Certificate | Who must trust the CA |
| --- | --- | --- |
| Evaluator | From a local CA that the deploy script creates | PS Service, `ps-cli` and every browser |
| Production on Azure | From Let's Encrypt | Nobody, because it is public |

| Program | Where it finds trusted CAs |
| --- | --- |
| PS Service | The file in `SSL_CERT_FILE`. With `psService.localCa.secretName`, the chart adds the local CA to the CAs of the system. |
| `ps-cli` on macOS and Windows | The trust store of the operating system. `SSL_CERT_FILE` and `SSL_CERT_DIR` are ignored. |
| `ps-cli` on Linux | `SSL_CERT_FILE` and `SSL_CERT_DIR`, otherwise the trust store of the operating system |
| Browser | The trust store of the operating system or the browser. Passkeys work only on a trusted HTTPS address. |

To trust the CA of an evaluator, see
[Trust the certificate authority](../../get-started/evaluate/client/#2-trust-the-certificate-authority).

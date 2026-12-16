---
title: Use your own identity provider
description: Let users log in with an existing identity provider, or connect PS Service to another one.
---

Every installation includes Authentik, and you do not have to change anything to use it. Choose another setup only if you need it:

| You want | Do this |
| --- | --- |
| Users to log in with an existing account, for example from Microsoft Entra ID | [Connect your provider to the bundled Authentik](#connect-your-provider-to-the-bundled-authentik) |
| To use an Authentik that you already run | [Use your own Authentik](#use-your-own-authentik) |
| To replace Authentik with another provider | [Check that Claude can use your provider](#check-that-claude-can-use-your-provider) |

## Connect your provider to the bundled Authentik

This is also the only way to use a provider that Claude cannot log in to directly, such as Entra.

1. [Open the Authentik admin UI](../../operate/access/#open-the-authentik-admin-ui).
2. Add an OAuth or OIDC source for your provider. Follow the
   [Authentik documentation](https://docs.goauthentik.io/users-sources/sources/).

The login page then offers your provider too, for example as "Sign in with Microsoft". Users who registered with an invitation can
still log in. Do not change the `psService.auth` values, because PS Service still gets its tokens from Authentik.

## Use your own Authentik

You need an application and an OAuth2 provider in your Authentik, with the same
[grants and redirect URIs](../../reference/identity-provider/#grants-and-redirect-uris-of-the-ps-cli-provider) as the bundled one.
The flow for device codes must also be set on its brand, or `ps-cli auth login` opens a page that does not exist.

1. Set these values in the `values.yaml` of your [installation](../server/):

   ```yaml
   psService:
     auth:
       issuer: https://<authentik-hostname>/application/o/<application-slug>/
       audience: <provider-client-id>
       cliClientId: <provider-client-id>
       scopes: openid profile email offline_access
     authzBootstrapOwner:
       subject: <sub of the owner>
       issuer: https://<authentik-hostname>/application/o/<application-slug>/
   ```

2. Run the [install command](../server/#5-install).

At startup, PS Service reads the discovery document of the issuer. If it cannot reach the issuer, or finds no usable key or
algorithm, it does not start and names the issuer in its log.

If you do not use Helm, set the [environment variables](../../reference/identity-provider/#settings) and `PS_PUBLIC_URL` instead.

## Check that Claude can use your provider

:::caution[Not verified]
Policy System has been tested with Authentik only.
:::

Claude can log in directly if your provider has all of these:

- A public client that you register in advance. Dynamic client registration is not used.
- Access tokens whose `aud` is equal to `PS_AUTH_AUDIENCE`
- The authorization-code grant with PKCE (`S256`)
- The two [redirect URIs](../../reference/identity-provider/#grants-and-redirect-uris-of-the-ps-cli-provider) of Claude

There is no direct login if your provider cannot offer such a client, or if it enforces the `resource` parameter of RFC 8707 in a
way that conflicts with the MCP authorization specification. Entra does this. In that case,
[connect your provider to the bundled Authentik](#connect-your-provider-to-the-bundled-authentik).

---
title: "CUC-01: First login and session"
description: How a user of ps-client logs in, stays logged in and logs out.
---

| | |
| --- | --- |
| Actor | Any user with an account at the configured OIDC provider: the first user, whom the deployment creates, or an invited user ([CUC-02](../invite-user/)) |
| Goal | A logged-in session that shows who the user is, with tokens the user never sees, and that returns to the Login Screen when it ends |

## Entry points

- ps-client is started on desktop or web without a valid session. The Login Screen is then the only surface.
- A person opens their invitation link for the first time.

## Preconditions

- PS Service is deployed and its OIDC provider can be reached. This is normally the bundled Authentik, which can pass the login on to another provider. The client notices no difference, because it uses only OIDC with the configured issuer.
- The account exists at the provider. The deployment creates the first user as an administrator of Authentik, with a link to register a passkey. Others get an invitation. There is no password in either case.

## Beats

1. **Locked.** The Login Screen is shown alone, without panes and without data from an earlier user. "Don't Panic!" stands in large friendly letters in the middle of the screen.
2. **Log in.** One action starts an OIDC flow with authorization code and PKCE. The user logs in with the login passkey, on the pages of the provider. A person with an invitation registers that passkey first. It is not the passkey that
   signs approvals in PS Service (CUC-06, CUC-07 and CUC-10). That one belongs to another relying party and is registered later, at the first signature.
3. **Land.** The User Pane shows the user's identity, the Inbox and the Library. Both are empty for a new user. Every call to PS Service now carries the token of the session. What the user may do depends on their AccessRoles, not on the login.
4. **First owner.** The user whom the operator configured as owner becomes `SystemOwner` with their first authorized call. They can go straight on to inviting users (CUC-02) and granting roles ([CUC-03](../manage-access-role/)). Everyone else starts as
   `AuthenticatedUser` only, also if they log in before the owner.
5. **Session life.** Tokens are refreshed silently. If the session ends or is revoked during work, the surfaces turn grey and the Login Screen returns. Nothing is lost, because conversations, artifacts and drafts are on the server. After a new login the user continues where they were ([CUC-11](../return-and-resume/)).
6. **Log out.** The user logs out in the User Pane. The local tokens are deleted and the Login Screen returns. Nothing on the server changes.

## Artifacts

None. This is the only use case that needs neither the Chat Pane nor the Artifact Pane.

## Approvals and notifications

None. The login passkey belongs to the provider, not to the signing of PS Service.

## Contracts touched

- **PSC-9 Authentication flows:** the login half, from the desktop shell and from a web page. SP-5 tests it, and TD-2 and TD-5 decide how the redirect returns and where the tokens are.
- **PSC-12 The caller's own grants:** for the identity in the User Pane and for everything that depends on a role.
- **PSC-6 Conversation persistence** and **H-5 Session persistence:** nothing is lost when a session ends, and it is restored after login.
- **NFR-1, NFR-3, NFR-6:** the same login on desktop and web, no old data shown as current, and no credential in the client except the user's own session.

## Decided

- **Where tokens are kept.** On the web in a backend for frontend, on the desktop in the keychain. See [Authentication](../../technology/#authentication-td-5). SP-3 and SP-5 must confirm it.
- **Reading your own roles.** Only administrators can call `list-access-roles`, so the client could not ask who the user is and what they may do. PSC-12 adds this. The client uses it to show what is possible, instead of trying an action and showing the refusal. Refusals are still shown by name.
- **No message about becoming owner.** The User Pane already shows `SystemOwner`.
- **No warning before a session ends.** The lifetime of sessions and refresh tokens is configured at the provider, and the client says nothing about it.

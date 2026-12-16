---
title: "CUC-02: Invite a user"
description: How an administrator creates an invitation link in ps-client.
---

| | |
| --- | --- |
| Actor | `SystemAdmin` or `SystemOwner` |
| Goal | An invitation link for one confirmed email address, to be used once. The administrator delivers it, because no email is sent |

## Entry points

- A new conversation: "invite pat@example.com". For an evaluator this is the next step after CUC-01.
- The Library, to resume the conversation ([CUC-11](../return-and-resume/)).

## Preconditions

- The user holds `SystemAdmin` or `SystemOwner`.
- PS Service has its own credential for Authentik. The client never talks to Authentik and never holds that credential (NFR-6).

## Beats

1. **Ask.** The administrator says whom to invite. If the exact email address is missing, the AI asks for it. It never guesses or completes an address.
2. **Confirm.** The AI repeats the address, and the administrator confirms it. The AI says what is at stake: an invitation to a wrong address cannot be unsent.
3. **Create.** PS Service writes the audit row before it calls Authentik. If that fails, no invitation is created. On success the link appears in the conversation, with a button to copy it. Each failure is named: access denied, roles cannot be read (so access is denied), an implausible email address (to be corrected, not retried), Authentik cannot be reached, or the audit trail is unavailable (nothing was created).
4. **Deliver.** The AI says every time that no email was sent. The administrator sends the link through a channel they already use.
5. **Hand over.** The invited person registers a passkey, as in [CUC-01](../first-login/). They start as `AuthenticatedUser` only, so the next step is to grant them a role ([CUC-03](../manage-access-role/)).

## Artifacts

None. The result is a link and an address, and the conversation holds both.

## Approvals and notifications

None. An invitation is an administrative change that is confirmed in the chat, not a lifecycle boundary. The invited person is outside the system until they register.

## Contracts touched

- **H-1 Tool loop:** the client makes the call.
- **H-4 Permissions and approvals:** the confirmation of the exact address.
- **PSC-6 Conversation persistence:** the conversation is stored, with the link in it.

## Decided

- **The link stays in the stored conversation.** The audit trail records the address but never the link. A stored link is still acceptable, because it works once, is bound to one address and expires after 30 minutes. This is the first concrete case of [Q-11](../../#open-questions).
- **V1 has no list of invitations and cannot revoke one.** Only the admin interface of Authentik can, which an operator reaches through `kubectl port-forward`, and ps-client points there. A forgotten invitation needs no cleanup, because it lapses after 30 minutes. One to a wrong address can be revoked there or left to lapse.

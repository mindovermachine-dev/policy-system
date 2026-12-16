---
title: "CUC-03: Grant or revoke an access role"
description: How an administrator changes the access roles of a user in ps-client.
---

| | |
| --- | --- |
| Actor | `SystemAdmin` or `SystemOwner`. The [authorization rules](../../../ps-service/authorization/#granting-and-revoking) decide which roles each of them can grant and revoke |
| Goal | One role granted to or revoked from one user, recorded in the audit trail, with a warning when only one `SystemOwner` is left |

## Entry points

- A new conversation: "make Pat a PolicyManager". For an evaluator this follows the first login of an invited user.
- The Library, to resume the conversation ([CUC-11](../return-and-resume/)).

## Preconditions

- The user holds `SystemAdmin` or `SystemOwner`, also to see the list of assignments.
- Only a `SystemOwner` can grant `SystemAdmin` or `SystemOwner`. Both can grant `PolicyManager` and `ComplianceOfficer`.
- Nobody can be granted `AuthenticatedUser`. Every logged-in user has it.

## Beats

1. **Survey.** A read-only report lists every assignment, with who granted it and when. If `system_owner_floor_warning` is true, exactly one active `SystemOwner` is left. The report says so prominently, because that person is a single point of failure.
2. **Choose.** The administrator names the exact `principal_subject`, the role, and whether to grant or revoke. The subject comes from the report or from the administrator. The AI never guesses or completes it.
3. **Confirm.** The AI repeats the user, the role and the direction, and the administrator confirms. It says that the change affects security and stays in the audit trail.
4. **Execute.** PS Service makes the change and records it. The warning about the last `SystemOwner` is shown again if it applies. A refusal is named and explained as a rule, not as a fault:
   - A `SystemAdmin` cannot change their own roles. A `SystemOwner` can, but cannot revoke their own `SystemOwner`.
   - The last active `SystemOwner` cannot be revoked.
   - The user's own role is too low for this change.
   - The roles cannot be read, so access is denied.
5. **Effect.** The change applies from the next call of the affected user. Nothing tells them, see below.

## Artifacts

- The list of assignments: a report.

The change itself is confirmed in the chat.

## Approvals and notifications

None. The confirmation in the chat is the only gate today.

## Contracts touched

- **H-1 Tool loop:** the client reads the list and makes the change.
- **H-4 Permissions and approvals:** the confirmation before a change that affects security.
- **PSC-6 Conversation persistence:** an informal record beside the audit trail.
- **PSC-10 Artifact type registry:** the report is neither edited nor scored.

## Open points

- **Finding a new user.** A newly registered user is not in the list before their first grant, because `AuthenticatedUser` is not stored. The administrator must get the `principal_subject` from the user or from Authentik, so there is a gap between CUC-02 and CUC-03. Two ideas: a list of users who have logged in, or an invitation that carries the subject. PSC-12 does not help, because it covers only the caller's own roles.
- **A passkey for granting `SystemOwner`.** It may be the change with the largest effect on security, but a confirmation in the chat is enough, while a merge in the graph needs a passkey. A role can be revoked again, which speaks for the lighter gate. This should be decided on purpose.
- **The affected user is not told.** This is a natural notification once PSC-7 exists.

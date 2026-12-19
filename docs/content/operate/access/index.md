---
title: Manage access
description: Access the cluster, replace the owner's passkeys, open the Authentik admin UI, grant roles and invite users.
---

## Access the cluster

This section is for a cluster that [the Azure script](../../install/azure/) created. The cluster has no local accounts, so `kubectl`
and `helm` need your Azure sign-in. Do this on each computer that you use.

The script gives access only to the person who runs it. Any other operator needs the role
`Azure Kubernetes Service RBAC Cluster Admin` on the cluster.

1. Install the [Azure CLI](https://learn.microsoft.com/cli/azure/install-azure-cli), [kubectl](https://kubernetes.io/docs/tasks/tools/)
   and [kubelogin](https://azure.github.io/kubelogin/install.html).
2. Sign in to Azure:

   ```bash
   az login
   az account set --subscription <subscription-id>
   ```

3. If you did not run the script on this computer, find the name of the cluster and get its settings:

   ```bash
   az aks list --resource-group rg-policy-system --query "[].name" -o tsv
   az aks get-credentials --resource-group rg-policy-system --name <cluster-name>
   ```

4. Let `kubectl` use your Azure sign-in:

   ```bash
   kubelogin convert-kubeconfig -l azurecli
   ```

5. Check the connection. The `ps-service` and `falkordb` pods must show `Running`.

   ```bash
   kubectl get pods
   ```

## Replace the owner's passkeys

Do this when the owner's only device is lost or stolen. The owner has two passkeys: a sign-in passkey in
Authentik, and a signing passkey in PS Service that approves merges, releases, unmerges and near-miss merges.
The reset removes both, so the lost device stops being a valid owner credential.

You need `kubectl` access to the cluster. You do not need an Azure login.

:::caution[An issued access token stays valid]
The reset prevents new access tokens, because refresh tokens are deleted first. An access token that the lost
device already has stays valid until it expires, because PS Service checks its signature and expiry locally.
The limit is the access token validity of the `ps-cli` provider in Authentik. The bundled blueprint leaves
Authentik's default.
:::

1. Make sure that the release is at the version in the `VERSION` file of your deploy bundle. If not, run
   `scripts/ps-upgrade.sh` from the same bundle. You can also run the deploy script without
   `--reset-owner-passkey`.
2. Make sure that the current `kubectl` context is the right cluster.
3. Run the reset with the email of the owner that is recorded in the release.

   For an evaluator, on the server:

   ```bash
   scripts/deploy-ps-eval.sh --reset-owner-passkey --owner-email <email>
   ```

   For production:

   ```bash
   scripts/deploy-ps-prod.sh --reset-owner-passkey --owner-email <email>
   ```

4. Check what the script will remove, the context and the hostname. To confirm, type `y` for an evaluator, or
   the complete owner email for production. If you decline, nothing changes.
5. Save the `owner-passkey-reset` line that the script prints. It is the only complete
   [record of the reset](#record-of-the-reset).
6. Open the new single-use link, and register a new sign-in passkey.

The signing passkey is re-enrolled at the next approval: the approval page asks the new device to enrol before
it signs.

### What the reset removes

In this order:

1. Every Authentik device of the owner, of every type.
2. Every Authentik session of the owner.
3. The owner's OAuth refresh tokens, then the access tokens.
4. The owner's app-password and API tokens, and any old recovery links.
5. The owner's signing passkeys in PS Service. Every approval that the owner requested and has not signed is
   voided. It can no longer be signed, and its outcome says that it was cancelled. Ask for a new approval.

The owner keeps the same Authentik user. The reset does not upgrade the release, and does not change a
certificate, hosts file or role.

If the shared Authentik API token belongs to the owner, the script keeps all of the owner's API tokens, because
it cannot tell which one is in use. It prints a warning before the link. To delete them, move the shared token
to an Authentik user who is not the owner, and run the reset again.

### Options and version check

The reset takes no other options of the deploy script than these:

| Option | Effect |
| --- | --- |
| `--owner-email <email>` | Names the owner. It must be the owner in the installed release. |
| `--yes` | Skips the question. It needs `--owner-email`. |

If the release and the bundle have different versions, the script stops before it changes anything and prints
both. An older release may not have the command that deletes the signing passkeys. The script skips this check
when there is no `VERSION` file (a clone), or when `PS_CHART_REF` names a chart that is not the published
chart.

### Record of the reset

Before the link, the script prints one line with the time in UTC:

```text
owner-passkey-reset <time> owner=<email> kube_context=<context> devices_deleted=N sessions_deleted=N oauth_tokens_revoked=N core_tokens_deleted=N core_tokens_kept=N signing_credentials_deleted=N approvals_voided=N
```

| Other log | What it records |
| --- | --- |
| Authentik event log | Deleted devices and app-password or API tokens. It does not record session, OAuth-token or endpoint-device deletions. |
| PS Service audit trail | The signing step, as one `passkey.revoke` row with the system actor `system:owner-passkey-reset` |

The person who ran the reset appears only in the printed line, as the `kubectl` context.

### If the reset fails

If a step fails, the script prints no link and exits with a non-zero code. It says how many devices, sessions,
OAuth tokens, app-password or API tokens, signing credentials and pending approvals remain. Run it again to
finish the reset.

If the signing step in the PS Service pod fails without a reason code, the error shows the last line the
command printed. `No module named ps_service.passkey_signing.revoke` means that the release is older than the
command. Upgrade the release first.

## Open the Authentik admin UI

The Ingress does not route the admin UI. You reach it through a port-forward.

Signing in there with the owner's passkey fails, because the passkey is bound to the hostname of the instance
and not to `localhost`. Use a recovery key for `akadmin` instead. `akadmin` is not the owner, so an owner reset
does not remove a token that you create there.

You do not need the admin UI to recover the owner. If a device is lost or stolen,
[replace the owner's passkeys](#replace-the-owners-passkeys).

1. Use a computer with `kubectl` access to the cluster. For an evaluator, this is the server. For production,
   see [Access the cluster](#access-the-cluster).
2. Start the port-forward, and leave the terminal open:

   ```bash
   kubectl port-forward svc/policy-system-authentik-server 9000:80
   ```

3. In a second terminal, create a recovery key that works once and expires after 10 minutes:

   ```bash
   kubectl exec deploy/policy-system-authentik-worker -- ak create_recovery_key 10 akadmin
   ```

   It prints a path that starts with `/auth/recovery/use-token/`.
4. If your browser is on another computer, forward the port to it. Run this on that computer, and leave the
   terminal open. Windows 10 and 11 include `ssh`.

   ```bash
   ssh -N -L 9000:127.0.0.1:9000 <user>@<server address>
   ```

5. Open the printed path on `http://localhost:9000`. It signs you in as the superuser `akadmin`, with no
   passkey.
6. When you are signed in, open `http://localhost:9000/auth/if/admin/`. If you open it earlier, Authentik
   redirects to an address without the `/auth` prefix, and the browser shows a 404.
7. When you are done, stop the port-forward and `ssh` with Ctrl+C.

For what the Ingress does route, see
[Evaluator security](../../reference/evaluator-security/#what-is-exposed) or
[Production security](../../reference/production-security/#what-is-exposed).

## Grant or revoke a role

You need the role `SystemOwner` or `SystemAdmin`. For what each role allows and who can grant it, see
[Access roles](../../reference/roles/).

1. Ask Claude for the current roles. The list gives the subject of each user who has a role.

   ```text
   List everyone's access roles.
   ```

2. Ask Claude to grant or revoke a role, and confirm the user and the role:

   ```text
   Use the grant-access-role tool to grant ComplianceOfficer to <subject>.
   ```

   To revoke a role, use the `revoke-access-role` tool in the same way.

The subject is the user name in Authentik. For the owner, it is the email address that was given to the deploy script.

The skill is `ps-manage-access-roles`. It covers `SystemOwner`, `SystemAdmin` and `PolicyManager`. For `ComplianceOfficer`, name the
tool as above, or use the command line.

## Grant a role from the command line

1. Run `ps-cli auth login`. The script uses the stored token and the current `ps-cli` context.
2. Grant the role:

   ```bash
   scripts/grant-access-role.sh --principal <subject> --role ComplianceOfficer
   ```

`--role` is required. The script calls the `grant-access-role` tool, which is never available under the
local-test bypass.

## Invite a user

You need the role `SystemAdmin` or `SystemOwner`.

1. Ask Claude, and confirm the address:

   ```text
   Invite jane.doe@example.com to Policy System.
   ```

2. Copy the `invite_url` from the answer. If it starts with `http://policy-system-authentik-server/auth`, the public address is not
   set. Replace that part with `https://<hostname>/auth`.
3. Send the link to the user. Policy System does not send an email. Do not open the link yourself, because the first request uses
   it. It expires after 30 minutes.
4. Send the server address and the setup page: [Set up your computer](../../install/client/), or
   [Connect a computer to the evaluator](../../get-started/evaluate/client/).

The user chooses a user name, enters a name and an email address, and registers a passkey. There is no password.

The skill is `ps-invite-user`.

### If the invite link does not work

If the link has expired, was used already or is wrong, the user sees this message:

```text
This invitation link is no longer valid. Ask your administrator for a new invitation.
```

1. If the user already has an account, tell the user to sign in. The link was used to make that account.
2. Otherwise, [invite the user](#invite-a-user) again, with the same address.
3. Send the new link to the user. Tell the user to open it within 30 minutes.

Authentik deletes an expired invitation, so you cannot tell an expired link from a used or wrong one. A link preview in a chat
or mail program can use the link before the user opens it.

## Invite a user without Claude

Normally you [invite a user with Claude](#invite-a-user). Use these steps to invite someone when PS Service cannot, or to find out
whether a problem is in PS Service or in Authentik. An invitation that you create in this way is not in the audit trail of PS Service.

You need `kubectl` access to the cluster.

1. Start a port-forward, and leave the terminal open:

   ```bash
   kubectl port-forward svc/policy-system-authentik-server 9000:80
   ```

2. In a second terminal, read the API token into a variable. The token can do everything that an administrator can, so do not
   print or save it.

   ```bash
   AUTHENTIK_TOKEN="$(kubectl get secret policy-system-authentik-api-token \
     -o jsonpath='{.data.PS_AUTHENTIK_API_TOKEN}' | base64 -d)"
   ```

3. Create the invitation:

   ```bash
   curl -X POST http://localhost:9000/auth/api/v3/stages/invitation/invitations/ \
     -H "Authorization: Bearer $AUTHENTIK_TOKEN" -H "Content-Type: application/json" \
     -d '{"name":"example-invite","single_use":true}'
   ```

4. Copy the `pk` from the answer, and add it to this address. For an evaluator, the address starts with `https://<hostname>:30443`.

   ```text
   https://<hostname>/auth/if/flow/ps-invite-enrollment/?itoken=<pk>
   ```

5. Send the link to the user. Do not open it yourself, because the first request uses it.
6. Stop the port-forward with Ctrl+C.

For how invitations work, see [Identity provider](../../reference/identity-provider/#invitations).

---
title: Move an evaluator to ps.test
description: Give an evaluator that was installed under an older hostname the name ps.test.
---

The evaluator has one name, `ps.test`, with Authentik under `/auth/` as in production. Its issuer is
`https://ps.test:30443/auth/application/o/ps-cli/`. An evaluator that was installed under an older name
must move to it.

| Old name | Why it must move |
| --- | --- |
| Ends in `.local` | Claude Code cannot resolve `.local` names. It fails with `ENOTFOUND`, even when `/etc/hosts` maps the name. |
| `authentik.test` | Its Authentik issuer is at the root path: `https://authentik.test:30443/application/o/ps-cli/`. |

The hostname is also the issuer and the WebAuthn relying-party ID, so the move changes all three.
**The owner and every invited user must register a new passkey**, because a passkey is bound to the name
it was registered on.

:::caution[This procedure is unverified]
The complete procedure has not been verified on a live evaluator. One evaluator was moved from a former
name with problems that are still open. See the
[verification history](../../development/evaluator-verification/#verification-history).
:::

:::note[The name is permanent]
After anyone registers a signing passkey, the name cannot change again without losing every signing
passkey.
:::

## Move the evaluator

Do these steps on the server.

1. [Download the deploy bundle](../../get-started/evaluate/server/#2-download-the-deploy-bundle) of the latest
   release. If you use a clone, pull it.
2. Run `scripts/deploy-ps-eval.sh --owner-email <same email>`. Before the script changes the cluster, it
   prints what this machine still needs. Read that first.
3. Remove the lines for the old name from the hosts file. The script lists the lines that it found.
4. Add `<LAN address> ps.test` to the hosts file. The script prints the exact line. With
   `--apply-host-setup`, it adds the line with `sudo` when no line maps `ps.test`. It never changes or
   removes an existing line.
5. [Remove the old CA](#remove-the-old-ca) on this machine.
6. [Trust the new `ca.pem`](../../get-started/evaluate/client/#2-trust-the-certificate-authority) for TLS server
   authentication. The new CA permits only `ps.test`.
7. Wait until the script finishes. PS Service then uses the new issuer.
8. Clear the role assignments that were recorded under the old issuer. Do this **before the owner signs
   in**, and do not open the enrolment link before it. Never run this command against a production
   installation. It also deletes the grants of invited users, because their issuer changed too.

   ```bash
   POD=$(kubectl get pod -l app.kubernetes.io/component=ps-postgres -o jsonpath='{.items[0].metadata.name}')
   STATE_PW=$(kubectl get secret policy-system-ps-postgres-state-credentials \
     -o jsonpath='{.data.PS_STATE_POSTGRES_PASSWORD}' | base64 -d)
   kubectl exec "$POD" -- env PGPASSWORD="$STATE_PW" psql -h 127.0.0.1 -U ps_state -d ps_state \
     -c "DELETE FROM access_role_assignments;"
   ```

9. Open the new single-use link that the script printed, and register a new passkey. The script issues the
   link even though the old passkey is still listed.
10. Sign in as the owner and run a command that needs a role. The owner then gets `SystemOwner` under the new
    issuer.
11. [Invite the other users again](https://github.com/mindovermachine-dev/policy-system/blob/main/docs/artifacts/installation-guide.md#6-invite-users), or send them
    recovery links, and grant their roles again.
12. Reserve the address of the server in the DHCP settings of your router. The hosts line of every client
    points to it.

After signing in, the owner can delete the old passkey on the user settings page.

Step 8 is needed because `SystemOwner` is granted automatically only while the table is empty, and a grant
under the old issuer would block it. If someone other than the owner calls first, nothing is granted and
the table stays empty, so you can safely repeat the step.

## Move each client

Each user does these steps on their own computer.

1. Change the hosts line to `<LAN address> ps.test`.
2. [Remove the old CA](#remove-the-old-ca).
3. [Trust the new `ca.pem`](../../get-started/evaluate/client/#2-trust-the-certificate-authority). Never copy
   `ca.key`.
4. Register a new passkey with the new invitation or recovery link.
5. Run `ps-cli auth login`. The stored tokens belong to the old issuer.

## Remove the old CA

The script names the old CA by its subject and its SHA-1 and SHA-256 fingerprints, as hexadecimal without
colons. It keeps a copy in its state directory as `ca.replaced-<first 8 hex of the SHA-1>.pem`.

Use the commands that the script prints:

| System | Commands |
| --- | --- |
| macOS | `sudo security remove-trusted-cert -d <state dir>/ca.replaced-<first 8>.pem` clears the admin trust settings. Then `sudo security delete-certificate -Z <SHA-1> -t /Library/Keychains/System.keychain` deletes the certificate. |
| Debian, Ubuntu | `sudo rm /usr/local/share/ca-certificates/ps-local-ca.crt && sudo update-ca-certificates --fresh` |
| Fedora, RHEL | `sudo rm /etc/pki/ca-trust/source/anchors/ps-local-ca.pem && sudo update-ca-trust` |

## What the script changes

The script finds the old name and issuer in the recorded Helm values. In one pass:

- It creates a CA and a certificate for `ps.test`.
- It runs one `helm upgrade` that moves the issuer, the issuer of the first owner, the Authentik base URL
  and the `hostAliases` entry of PS Service, and waits for the rollouts.
- It restarts the Authentik pods, because the certificate checksum changed.

The redirect URIs and the audience (`ps-cli`) do not change. The redirect URIs hold no hostname.

Running the script again changes nothing: there is no second upgrade, hosts line or CA, and no duplicate
user.

If the recorded hostname is already `ps.test` and only the issuer differs, the script announces the role
reset of step 8 but issues no enrolment link. The passkeys are bound to the hostname, which did not change,
so they stay valid.

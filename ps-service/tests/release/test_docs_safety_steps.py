"""The commands of the risky operator procedures are on their page, in a safe order.

A missing command or a wrong order in these procedures loses data, leaves a lost device with access
or exposes a service. Only commands, flags, ports and names of secrets are checked, so the text
around them is free to change.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

_SITE = Path(__file__).resolve().parents[3] / "docs" / "content"
_PROCEDURES = {
    "back-up-ps-postgres": (
        "operate/backup/index.md",
        "## Back up PS Postgres",
        (
            "kubectl exec deploy/policy-system-ps-postgres --",
            "pg_basebackup -U postgres_admin -D - -Ft -X fetch -c fast",
            "tar tf",
        ),
    ),
    "back-up-authentik": (
        "operate/backup/index.md",
        "## Back up Authentik",
        ("pg_dump -U authentik -d authentik -Fc", "pg_restore -l"),
    ),
    "keep-the-passwords": (
        "operate/restore/index.md",
        "### Keep the PS Postgres passwords",
        (
            "kubectl get secret",
            "deploy/policy-system-ps-postgres --replicas=0",
            "helm upgrade",
            "--reset-then-reuse-values",
            "psPostgres.admin.existingSecret=",
            "psPostgres.state.existingSecret=",
            "psPostgres.signing.existingSecret=",
            "--wait-for-jobs",
        ),
    ),
    "restore-ps-postgres": (
        "operate/restore/index.md",
        "## Restore PS Postgres by hand",
        (
            "kubectl scale deploy/policy-system-ps-service deploy/policy-system-falkordb",
            "deploy/policy-system-ps-postgres --replicas=0",
            "rm -rf /pg/pgdata",
            "find /fdb -mindepth 1 -maxdepth 1 ! -name 'redis-data-*' -exec rm -rf {} +",
            "kubectl scale deploy/policy-system-ps-postgres --replicas=1",
            "helm upgrade",
            "--wait-for-jobs",
            "scripts/verify-backup-restore.sh verify-provision",
            "kubectl scale deploy/policy-system-ps-service --replicas=1",
            "scripts/verify-backup-restore.sh wait-ready",
            "gated_graphs",
        ),
    ),
    "replace-lost-database-passwords": (
        "operate/restore/index.md",
        "## If a credentials Secret is lost",
        (
            "ALTER ROLE postgres_admin PASSWORD",
            "ALTER ROLE ps_state PASSWORD",
            "ALTER ROLE ps_signing PASSWORD",
            "helm upgrade",
            "psPostgres.admin.existingSecret=",
        ),
    ),
    "run-the-upgrade-migrations-by-hand": (
        "operate/upgrade-notes/index.md",
        "### Run the step by hand",
        ("PS_STATE_ADMIN_POSTGRES_PASSWORD=", "python -m ps_service.graph_gateway.provision"),
    ),
    "replace-the-owner-passkeys": (
        "operate/access/index.md",
        "## Replace the owner's passkeys",
        (
            "`VERSION`",
            "scripts/ps-upgrade.sh",
            "scripts/deploy-ps-eval.sh --reset-owner-passkey --owner-email",
            "scripts/deploy-ps-prod.sh --reset-owner-passkey --owner-email",
        ),
    ),
    "lost-device-evaluator": (
        "operate/evaluator/index.md",
        "## Run the deploy script again",
        ("--reset-owner-passkey",),
    ),
    "lost-device-production": (
        "operate/production/index.md",
        "## Give the owner a new link",
        ("--reset-owner-passkey",),
    ),
    "lost-device-client": (
        "get-started/evaluate/client/index.mdx",
        "## If something goes wrong",
        ("--reset-owner-passkey",),
    ),
    "check-exposure-before-the-cluster": (
        "get-started/evaluate/server/index.mdx",
        None,
        (
            "scripts/deploy-ps-eval.sh --check-exposure",
            "--allow-public-host",
            "kind create cluster --config",
        ),
    ),
    "replace-an-older-cluster": (
        "get-started/evaluate/server/index.mdx",
        "### Replace an older cluster",
        (
            "operate/backup/",
            "kind delete cluster --name policy-system",
            "(#3-check-that-the-machine-is-safe-to-expose)",
        ),
    ),
    "recreate-the-cluster": (
        "operate/evaluator/index.md",
        "## Recreate the kind cluster",
        (
            "(../backup/)",
            "kind delete cluster --name policy-system",
            "scripts/deploy-ps-eval.sh --check-exposure",
            "kind create cluster",
        ),
    ),
    "limit-access-to-the-evaluator": (
        "reference/evaluator-security/index.md",
        "## What is exposed",
        ("To limit access", "`30443`", "firewall"),
    ),
    "trust-the-ca-for-tls-only": (
        "get-started/evaluate/client/index.mdx",
        "## 2. Trust the certificate authority",
        (
            "Never copy `ca.key`",
            "-r trustRoot -p ssl -k /Library/Keychains/System.keychain",
        ),
    ),
    "clear-the-roles-before-the-new-link": (
        "operate/evaluator-hostname/index.md",
        "## Move the evaluator",
        (
            "DELETE FROM access_role_assignments",
            "single-use link",
        ),
    ),
    "remove-the-old-ca": (
        "operate/evaluator-hostname/index.md",
        "## Remove the old CA",
        (
            "sudo security remove-trusted-cert -d",
            "sudo security delete-certificate -Z",
            "sudo rm /usr/local/share/ca-certificates/ps-local-ca.crt",
            "sudo update-ca-certificates --fresh",
            "sudo rm /etc/pki/ca-trust/source/anchors/ps-local-ca.pem",
            "sudo update-ca-trust",
        ),
    ),
}


def _section(page: str, heading: str | None) -> str:
    """Return the page, or its section under `heading`, as one line without line continuations."""
    text = (_SITE / page).read_text(encoding="utf-8")
    if heading is not None:
        assert f"\n{heading}\n" in text, f"{page} has no section {heading!r}"
        text = text.split(f"\n{heading}\n", 1)[1]
        level = len(heading) - len(heading.lstrip("#"))
        # Two hashes or more: a comment in a shell example starts with one.
        text = re.split(rf"^#{{2,{level}}} ", text, maxsplit=1, flags=re.MULTILINE)[0]
    return " ".join(text.replace("\\\n", " ").split())


@pytest.mark.parametrize("procedure", _PROCEDURES)
def test_procedure_gives_its_commands_in_order(procedure: str) -> None:
    page, heading, commands = _PROCEDURES[procedure]
    section = _section(page, heading)

    position = 0
    for command in commands:
        found = section.find(command, position)
        assert found >= 0, f"{page}: {command!r} is missing or comes too early"
        position = found + len(command)

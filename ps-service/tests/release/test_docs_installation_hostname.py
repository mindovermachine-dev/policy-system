"""The evaluator hostname documentation (`ps.test`, `.local` rejected, migration sections).

Reads the real markdown files off disk; no fakes. The evaluator pages of the site hold the
install and exposure text, the site holds the migration and evidence pages, and the
production installation guide keeps the surface table. Needles for earlier names are built by
concatenation so a repo-wide search for them stays empty.
Deliberately limited to absence rules, the option row, the surface-table rule and section
existence; the wording of the upgrade and evidence sections is reviewed by hand, not pinned here.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

_OLD_LOCAL = "authentik" + ".local"

_REPO = Path(__file__).resolve().parents[3]
_ARTIFACTS = _REPO / "docs" / "artifacts"
_INSTALL = _ARTIFACTS / "installation-guide.md"
_SITE = _REPO / "docs" / "content"
_EVAL_OVERVIEW = _SITE / "get-started" / "evaluate" / "index.md"
_EVAL_SERVER = _SITE / "get-started" / "evaluate" / "server" / "index.mdx"
_EVAL_CLIENT = _SITE / "get-started" / "evaluate" / "client" / "index.mdx"
_EVAL_SECURITY = _SITE / "reference" / "evaluator-security" / "index.md"
_EVAL_SCRIPT = _SITE / "reference" / "evaluator-script" / "index.md"
_EVAL_PAGES = (_EVAL_OVERVIEW, _EVAL_SERVER, _EVAL_CLIENT, _EVAL_SECURITY, _EVAL_SCRIPT)
_MIGRATION = _SITE / "operate" / "evaluator-hostname" / "index.md"
_EVALUATOR = _SITE / "operate" / "evaluator" / "index.md"
_ACCESS = _SITE / "operate" / "access" / "index.md"
_VERIFICATION = _SITE / "development" / "evaluator-verification" / "index.md"
_LIMITS = _SITE / "reference" / "service-limits" / "index.md"
_MOVED_PAGES = (
    *sorted((_SITE / "operate").rglob("*.md")),
    _VERIFICATION,
    _LIMITS,
)
_IDP = _ARTIFACTS / "idp-configuration-contract.md"
_VALUES_REFERENCE = _ARTIFACTS / "helm-chart-values-reference.md"
_DOCS = (_INSTALL, *_MOVED_PAGES, _IDP, _VALUES_REFERENCE, *_EVAL_PAGES)
_ISSUER_DOCS = (_INSTALL, _IDP, _VALUES_REFERENCE, _EVAL_SCRIPT)
_VERSION = re.compile(r"\d+\.\d+")
_OLD_NAME = "authentik" + ".test"


def _doc_id(path: Path) -> str:
    return path.relative_to(_REPO / "docs").as_posix()


def _text() -> str:
    return _INSTALL.read_text()


def _page_section(path: Path, heading: str) -> str:
    """The squashed text of `path` from the `##` line `heading` to the next `##` line."""
    lines = path.read_text().splitlines()
    assert lines.count(heading) == 1, f"expected {heading!r} exactly once in {path}"
    start = lines.index(heading) + 1
    end = next((i for i in range(start, len(lines)) if lines[i].startswith("## ")), len(lines))
    return _squash("\n".join(lines[start:end]))


def _squash(text: str) -> str:
    return re.sub(r"\s+", " ", text)


@pytest.mark.parametrize("path", [_INSTALL, *_EVAL_PAGES], ids=_doc_id)
def test_install_guides_have_no_mdns_five_second_delay_guidance(path: Path) -> None:
    for stale in ("mDNS", "5 seconds", "pauses for about 10"):
        assert stale not in path.read_text(), stale


@pytest.mark.parametrize("path", _DOCS, ids=_doc_id)
def test_docs_never_name_the_old_default_hostname(path: Path) -> None:
    assert _OLD_LOCAL not in path.read_text()


def test_guide_names_the_default_hostname_and_the_local_rejection() -> None:
    assert "https://ps.test:30443/auth/application/o/ps-cli/" in _squash(_text())
    assert "rejects any `--hostname` that ends in `.local`" in _page_section(
        _EVAL_SCRIPT, "## Hostname"
    )


@pytest.mark.parametrize("surface", ["| Claude Code (CLI) |", "| Claude Desktop - Code tab |"])
def test_surface_table_rows_state_the_evaluator_hostname_status(surface: str) -> None:
    rows = [line for line in _text().splitlines() if line.startswith(surface)]

    assert len(rows) == 1
    assert "ps.test" in rows[0]
    assert "pending" in rows[0] or re.search(
        r"verified \((?:Claude Code|Desktop app) \d[\d.]*\)", rows[0], re.IGNORECASE
    )


def test_nothing_claims_the_evaluator_hostname_verified_without_a_version() -> None:
    claims = [
        line
        for line in _text().splitlines()
        if "evaluator on `ps.test`" in line
        and re.search(r"\bverified\b", line, re.IGNORECASE)
        and "pending" not in line
        and not _VERSION.search(line)
    ]

    assert claims == []


def test_migration_page_covers_both_older_names() -> None:
    page = _MIGRATION.read_text()

    assert "| Ends in `.local` |" in page
    assert f"| `{_OLD_NAME}` |" in page


def test_values_reference_row_states_the_script_default_and_the_local_rejection() -> None:
    rows = [
        line
        for line in (_ARTIFACTS / "helm-chart-values-reference.md").read_text().splitlines()
        if line.startswith("| `psService.authentikHostname`")
    ]

    assert len(rows) == 1
    assert "`ps.test`" in rows[0]
    assert "`.local`" in rows[0]


def test_idp_contract_says_the_redirect_uris_hold_no_hostname() -> None:
    text = (_ARTIFACTS / "idp-configuration-contract.md").read_text()
    section = text.split("### Grants and redirect URIs of the `ps-cli` provider", 1)[1]
    section = section.split("\n## ", 1)[0].split("\n### ", 1)[0]

    assert "no hostname" in section


_CHECK = "scripts/deploy-ps-eval.sh --check-exposure"
_KIND_CREATE = "kind create cluster --config"


_EXPOSURE_STEP = "## 3. Check that the machine is safe to expose"
_CLUSTER_STEP = "## 4. Create the cluster"


def test_evaluator_guide_runs_the_exposure_check_before_creating_the_cluster() -> None:
    text = _EVAL_SERVER.read_text()
    step = _page_section(_EVAL_SERVER, _EXPOSURE_STEP)

    assert _CHECK in step
    assert text.index(_CHECK) < text.index(_KIND_CREATE)
    assert "--allow-public-host" in step


def test_evaluator_guide_recreate_path_points_back_to_the_exposure_check() -> None:
    step = _page_section(_EVAL_SERVER, _CLUSTER_STEP)
    delete, separator, after = step.partition("kind delete cluster --name policy-system")

    assert separator
    assert "destroys the graph and both Postgres databases" in delete
    assert "exposure check in step 3 again" in after.split(_KIND_CREATE, 1)[0]


def test_operations_guide_recreate_path_runs_the_exposure_check_first() -> None:
    section = _page_section(_EVALUATOR, "## Recreate the kind cluster")

    assert _CHECK in section
    assert section.index(_CHECK) < section.index("kind create cluster")


def test_exposed_section_describes_the_preflight_and_the_flag() -> None:
    section = _page_section(_EVAL_SECURITY, "## The exposure check")

    assert "--check-exposure" in section
    assert "--allow-public-host" in section
    assert "100.64" in section


def test_guide_says_a_multi_homed_rerun_needs_the_flag_on_both_calls() -> None:
    assert "on both calls" in _page_section(_EVAL_SECURITY, "## The exposure check")


def test_exposed_section_explains_the_configured_approval_origins() -> None:
    section = _page_section(_EVAL_SECURITY, "## Approval-page names")

    assert "psService.passkeySigning.allowedOrigins" in section
    assert "421" in section
    assert "https://<hostname>:30443" in section
    assert "localhost:8000" not in section


def test_operations_guide_documents_the_allowed_approval_origins() -> None:
    section = _page_section(_LIMITS, "## Approval addresses")

    assert "psService.passkeySigning.allowedOrigins" in section
    assert "PS_PASSKEYSIGNING_ALLOWED_ORIGINS" in section
    assert "421" in section
    assert "rp_id" in section
    assert "first" in section


def test_architecture_doc_states_the_configured_origins_and_host_rejection() -> None:
    text = _squash(
        (_REPO / "docs" / "architecture" / "ps-service-container-architecture.md").read_text()
    )

    assert "PS_PASSKEYSIGNING_ALLOWED_ORIGINS" in text
    assert "421" in text


def test_install_guide_describes_the_constrained_short_lived_ca() -> None:
    certificates = _page_section(_EVAL_SCRIPT, "## Local certificates")
    key_rows = [
        line for line in _EVAL_SECURITY.read_text().splitlines() if line.startswith("| `ca.key`")
    ]

    assert "name constraint" in certificates
    assert "730 days" in certificates
    assert "TLS server authentication" in certificates
    assert "CA replacement" in certificates
    assert len(key_rows) == 1
    assert "only for the evaluator hostname" in key_rows[0]
    assert "Never copy it" in key_rows[0]
    assert "Share `ca.pem` only" in key_rows[0]


def test_architecture_doc_says_the_evaluator_ca_is_name_constrained_and_tls_only() -> None:
    text = _squash((_REPO / "docs" / "architecture" / "customer-azure-deployment.md").read_text())
    counterpart = text.split("**The evaluator counterpart.**", 1)[1].split(
        "**Secret provisioning", 1
    )[0]

    assert "name-constrained" in counterpart
    assert "TLS server authentication" in counterpart


_ROOT_ISSUER = ":30443" + "/application/o/"
_ROOT_ADMIN_UI = ":30443" + "/if/admin/"
_ROOT_PORT_FORWARD_ADMIN_UI = "127.0.0.1:9000" + "/if/admin/"


@pytest.mark.parametrize("path", _DOCS, ids=_doc_id)
def test_docs_give_no_evaluator_issuer_or_admin_ui_without_the_auth_prefix(path: Path) -> None:
    text = path.read_text()
    if path == _MIGRATION:
        text = text.replace(f"https://{_OLD_NAME}{_ROOT_ISSUER}", "")

    assert _ROOT_ISSUER not in text
    assert _ROOT_ADMIN_UI not in text
    assert _ROOT_PORT_FORWARD_ADMIN_UI not in text


@pytest.mark.parametrize("path", _ISSUER_DOCS, ids=_doc_id)
def test_docs_state_the_evaluator_issuer_under_the_auth_prefix(path: Path) -> None:
    text = _squash(path.read_text())

    assert "https://<hostname>:30443/auth/application/o/ps-cli/" in text or (
        "https://ps.test:30443/auth/application/o/ps-cli/" in text
    )


@pytest.mark.parametrize("path", [_INSTALL, _ACCESS], ids=_doc_id)
def test_guides_open_the_evaluator_admin_ui_through_a_port_forward_under_the_auth_prefix(
    path: Path,
) -> None:
    text = _squash(path.read_text())

    assert (
        "http://127.0.0.1:9000/auth/if/admin/" in text
        or "http://localhost:9000/auth/if/admin/" in text
    )
    assert "https://ps.test:30443/auth/if/admin/" not in text


def test_values_reference_gives_the_evaluator_authentik_base_url_under_the_auth_prefix() -> None:
    text = _squash((_ARTIFACTS / "helm-chart-values-reference.md").read_text())

    assert "evaluator `https://<hostname>:30443/auth`" in text
    assert "`AUTHENTIK_WEB__PATH=/auth/`" in text


def test_evaluator_guide_maps_the_name_to_the_lan_address_and_trusts_for_tls_only() -> None:
    client = _page_section(_EVAL_CLIENT, "## 2. Trust the certificate authority")
    reference = _page_section(_EVAL_SCRIPT, "## LAN address")

    assert "--lan-address" in reference
    assert "default route" in reference
    assert "never edited" in reference
    assert "-r trustRoot -p ssl -k /Library/Keychains/System.keychain" in client
    assert "TLS server authentication" in client
    assert "`ca.pem`" in client
    assert "Never copy `ca.key`" in client.split("<Tabs", 1)[0]
    assert "Reserve this machine's address" in _page_section(
        _EVAL_SERVER, "## 7. Let other computers connect"
    )


def test_the_migration_page_is_the_only_moved_page_that_names_the_old_name() -> None:
    assert [page for page in _MOVED_PAGES if _OLD_NAME in page.read_text()] == [_MIGRATION]


def test_migration_page_says_all_passkeys_must_be_registered_again() -> None:
    page = _squash(_MIGRATION.read_text())

    assert "The owner and every invited user must register a new passkey" in page


def test_migration_page_names_the_old_ca_removal_commands() -> None:
    section = _page_section(_MIGRATION, "## Remove the old CA")

    assert "sudo security remove-trusted-cert -d" in section
    assert "admin trust settings" in section
    assert "sudo security delete-certificate -Z" in section
    assert "-t /Library/Keychains/System.keychain" in section
    assert "sudo rm /usr/local/share/ca-certificates/ps-local-ca.crt" in section
    assert "sudo update-ca-certificates --fresh" in section
    assert "sudo rm /etc/pki/ca-trust/source/anchors/ps-local-ca.pem" in section
    assert "sudo update-ca-trust" in section
    assert "SHA-1" in section
    assert "SHA-256" in section


def test_migration_page_resets_the_roles_before_the_owner_signs_in() -> None:
    steps = _page_section(_MIGRATION, "## Move the evaluator")

    assert "Remove the lines for the old name from the hosts file" in steps
    assert "`<LAN address> ps.test`" in steps
    assert "never changes or removes an existing line" in steps
    assert "before the owner signs in" in steps
    assert "Never run this command against a production installation" in steps
    assert steps.index("DELETE FROM access_role_assignments") < steps.index("new single-use link")
    assert "DHCP" in steps


def test_migration_page_covers_clients_permanence_and_its_verification_status() -> None:
    page = _squash(_MIGRATION.read_text())
    clients = _page_section(_MIGRATION, "## Move each client")

    assert "`<LAN address> ps.test`" in clients
    assert "Never copy `ca.key`" in clients
    assert "ps-cli auth login" in clients
    assert "The name is permanent" in page
    assert "signing passkey" in page
    assert "https://ps.test:30443/auth/application/o/ps-cli/" in page
    assert "This procedure is unverified" in page
    assert "127.0.0.1 ps.test" not in page


def test_migration_page_covers_an_issuer_only_change() -> None:
    section = _page_section(_MIGRATION, "## What the script changes")

    assert "only the issuer differs" in section
    assert "issues no enrolment link" in section


def test_evidence_section_records_ps_test_and_rehearses_the_migration() -> None:
    section = _VERIFICATION.read_text().split("## Record evidence", 1)[1]

    assert "Evaluator hostname:               ps.test" in section
    assert "(../../operate/evaluator-hostname/)" in section


def test_verification_page_records_what_is_and_is_not_verified_on_the_new_name() -> None:
    open_checks = _page_section(_VERIFICATION, "## Open checks")
    history = _page_section(_VERIFICATION, "## Verification history")

    assert (
        "A call that only the owner can make, after the move to `ps.test` | Not done" in open_checks
    )
    assert "Move to `ps.test` on macOS, 2026-10-20 Partly verified" in history

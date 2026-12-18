"""Helm release: Authentik-issuer wiring + narrow no-op comparison.

`issuer`/`audience`/`cliClientId`/`scopes` are fixed constants pointed at the bundled Authentik
instance (no tenant app registrations), using a path-based issuer shape
(`https://<hostname>/auth/application/o/ps-cli/`, sharing PS Service's own already-resolved
hostname, not a second Authentik-only hostname).

The no-op comparison covers the leaf fields `release_values_json` sets -- `llm.existingSecret`,
`psService.auth.*`, the bootstrap owner, the Authentik URLs, `psService.publicUrl` and the
`ingress.*` values -- matching `ensure_release`'s own shape.

`psService.auth.audience`/`cliClientId` are both the fixed literal `ps-cli` (one OAuth2
Provider, one Application, both named `ps-cli`, no separate API-app/CLI-app split). `scopes` is
`openid profile email offline_access` -- the blueprint's actual `property_mappings` (without an
`offline_access` scope mapping bound to the Provider, Authentik never issues a `refresh_token`,
breaking every ps-cli command after the first `auth login`), never an
`api://<id>/access_as_user` URI form.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, cast

if TYPE_CHECKING:
    from conftest import DeployPsFixture

# Mirrors scripts/deploy-ps-prod.sh's own HELM_RELEASE_NAME/LLM_SECRET_NAME/AUTHENTIK_APP_SLUG/
# AUTHENTIK_SCOPES literals -- hardcoded here rather than imported, same precedent as every other
# deploy_ps test module (conftest.py isn't a runtime-importable module from a test file collected
# this way).
HELM_RELEASE_NAME = "policy-system"
LLM_SECRET_NAME = "policy-system-llm-credentials"
AUTHENTIK_APP_SLUG = "ps-cli"
AUTHENTIK_SCOPES = "openid profile email offline_access"
# Mirrors conftest.py's DEFAULT_OWNER_EMAIL (what `fill_tls_contact_email` writes).
DEFAULT_OWNER_EMAIL = "owner@example.test"
# PS Service reaches Authentik in-cluster (never through the public Ingress, which
# does not route the admin API); the invitee-facing link is built from the public URL instead.
AUTHENTIK_IN_CLUSTER_BASE_URL = "http://policy-system-authentik-server/auth"


def _llm_values(values: dict[str, object]) -> dict[str, object]:
    """Narrows `values["llm"]` to a mapping whose entries may themselves be mappings."""
    return cast("dict[str, object]", values["llm"])


def _llm(values: dict[str, object]) -> dict[str, str]:
    """Narrows `values["llm"]` from `read_helm_release_values`'s generic `dict[str, object]`
    (the release payload's shape is untyped JSON) down to `dict[str, str]` for this module's one
    leaf string field -- basedpyright strict mode has no way to know the nested shape itself, so
    an explicit cast is unavoidable to index a second level in.
    """
    return cast("dict[str, str]", values["llm"])


def _auth(values: dict[str, object]) -> dict[str, str]:
    """Narrows `values["psService"]["auth"]` the same way `_llm` narrows `values["llm"]` -- see
    its docstring for why the cast is unavoidable.
    """
    ps_service = cast("dict[str, object]", values["psService"])
    return cast("dict[str, str]", ps_service["auth"])


def _authentik(values: dict[str, object]) -> dict[str, str]:
    """Narrows `values["psService"]["authentik"]` like `_auth` narrows `auth`."""
    ps_service = cast("dict[str, object]", values["psService"])
    return cast("dict[str, str]", ps_service["authentik"])


def _public_url(values: dict[str, object]) -> str:
    """Narrows `values["psService"]["publicUrl"]` like `_auth` narrows `auth`."""
    ps_service = cast("dict[str, object]", values["psService"])
    return cast("str", ps_service["publicUrl"])


def _bootstrap_owner(values: dict[str, object]) -> dict[str, str]:
    """Narrows `values["psService"]["authzBootstrapOwner"]` the same way `_auth` narrows
    `values["psService"]["auth"]`.
    """
    ps_service = cast("dict[str, object]", values["psService"])
    return cast("dict[str, str]", ps_service["authzBootstrapOwner"])


def _seed(fixture: DeployPsFixture) -> None:
    fixture.fill_tls_contact_email()
    fixture.seed_subscription()


def _upgrade_calls(fixture: DeployPsFixture) -> list[str]:
    """Filters `read_helm_log()` down to only the "policy-system" release's own `upgrade
    --install` calls -- a fresh run also `helm upgrade --install`s a separate "cert-manager"
    release, which would otherwise be miscounted here as a change to this release.
    """
    return [
        line
        for line in fixture.read_helm_log()
        if line.startswith(f"upgrade --install {HELM_RELEASE_NAME} ")
    ]


def test_fresh_release_sets_existing_secret_and_authentik_issuer_audience_cli_client_id_and_scopes(
    deploy_ps_fixture: DeployPsFixture,
) -> None:
    _seed(deploy_ps_fixture)

    deploy_ps_fixture.run_deploy("--yes", expect=0)

    values = deploy_ps_fixture.read_helm_release_values(HELM_RELEASE_NAME)
    assert values is not None, "helm upgrade --install was never called"
    assert _llm(values)["existingSecret"] == LLM_SECRET_NAME
    auth = _auth(values)
    # Path-based issuer: "https://<same-hostname-as-ps-service>/auth/
    # application/o/ps-cli/" -- never a second, Authentik-only hostname.
    assert auth["issuer"].startswith("https://")
    assert auth["issuer"].endswith(f"/auth/application/o/{AUTHENTIK_APP_SLUG}/")
    assert auth["audience"] == AUTHENTIK_APP_SLUG
    assert auth["cliClientId"] == AUTHENTIK_APP_SLUG
    assert auth["scopes"] == AUTHENTIK_SCOPES


def test_issuer_is_path_based_under_ps_services_own_hostname_never_a_second_hostname(
    deploy_ps_fixture: DeployPsFixture,
) -> None:
    """The issuer is path-based, because one Azure Public IP has exactly one
    `dnsSettings.domainNameLabel`, which rules out a dual-hostname design. The issuer's hostname
    must be the *exact same* hostname as `psService.publicUrl` and `psService.authentik.publicUrl`
    (the hostname the chart Ingress is rendered for), never an external IdP's host, and never a
    distinct `auth-*` label.
    """
    _seed(deploy_ps_fixture)

    deploy_ps_fixture.run_deploy("--yes", expect=0)

    values = deploy_ps_fixture.read_helm_release_values(HELM_RELEASE_NAME)
    assert values is not None
    issuer = _auth(values)["issuer"]
    assert "login.microsoftonline.com" not in issuer

    issuer_hostname = issuer.removeprefix("https://").split("/", 1)[0]
    assert _public_url(values) == f"https://{issuer_hostname}"
    assert _authentik(values)["publicUrl"] == f"https://{issuer_hostname}/auth"
    ingress = cast("dict[str, object]", values["ingress"])
    assert ingress["enabled"] is True


def test_scopes_includes_offline_access_so_ps_cli_ever_receives_a_refresh_token(
    deploy_ps_fixture: DeployPsFixture,
) -> None:
    """IMPL_SLICE_0B's Bug 3 (live-checkpoint finding): without `offline_access` in the
    advertised scopes, ps-cli's device-flow login never receives a `refresh_token` from
    Authentik, breaking every command after the very first `auth login`.
    """
    _seed(deploy_ps_fixture)

    deploy_ps_fixture.run_deploy("--yes", expect=0)

    values = deploy_ps_fixture.read_helm_release_values(HELM_RELEASE_NAME)
    assert values is not None
    scopes = _auth(values)["scopes"]
    assert "offline_access" in scopes.split()


def test_audience_and_cli_client_id_are_both_the_fixed_ps_cli_literal_not_an_entra_app_id(
    deploy_ps_fixture: DeployPsFixture,
) -> None:
    """One fixed OAuth2 Provider/Application (`ps-cli`), never a separate
    API-app/CLI-app split -- `audience` and `cliClientId` are the SAME literal, not two distinct
    app IDs.
    """
    _seed(deploy_ps_fixture)

    deploy_ps_fixture.run_deploy("--yes", expect=0)

    values = deploy_ps_fixture.read_helm_release_values(HELM_RELEASE_NAME)
    assert values is not None
    auth = _auth(values)
    assert auth["audience"] == "ps-cli"
    assert auth["cliClientId"] == "ps-cli"
    assert auth["audience"] == auth["cliClientId"]


def test_rerun_with_unchanged_inputs_makes_no_helm_upgrade_call(
    deploy_ps_fixture: DeployPsFixture,
) -> None:
    """A rerun against unchanged inputs makes zero `helm upgrade`
    calls (not merely "reports success" -- the call itself must not happen).
    """
    _seed(deploy_ps_fixture)

    deploy_ps_fixture.run_deploy("--yes", expect=0)
    first_calls = _upgrade_calls(deploy_ps_fixture)
    assert len(first_calls) == 1

    deploy_ps_fixture.run_deploy("--yes", expect=0)
    second_calls = _upgrade_calls(deploy_ps_fixture)

    assert second_calls == first_calls


def test_rerun_only_compares_the_script_set_fields_not_falkordb_or_llm_provider_from_values_azure(
    deploy_ps_fixture: DeployPsFixture,
) -> None:
    """Seeds `helm get values` with the fields a fresh run would itself produce, PLUS extra
    fields that only ever come from `-f values-azure.yaml` and this script never sets itself
    (`falkordb.persistence.durableStorageClass`, `llm.provider`, `psService.service.type`) --
    proving the no-op comparison still reports "unchanged" (no new `helm upgrade` call) despite
    those extra fields being present. A whole-object comparison (the bug this guards, per the
    spike's own "Bugs found and fixed" section) would never match here, since
    `release_values_json` never produces `falkordb`/`llm.provider`/`psService.service` keys at
    all -- permanently defeating idempotency.

    The exact issuer value must be read back from a first real run rather than hardcoded, since
    it is now derived from the fixture's own seeded public-IP/DNS-label state, not a static
    tenant-id literal.
    """
    _seed(deploy_ps_fixture)
    deploy_ps_fixture.run_deploy("--yes", expect=0)
    first_values = deploy_ps_fixture.read_helm_release_values(HELM_RELEASE_NAME)
    assert first_values is not None
    first_auth = _auth(first_values)
    upgrade_calls_after_first_run = len(_upgrade_calls(deploy_ps_fixture))

    deploy_ps_fixture.seed_helm_release(
        {
            "llm": {**cast("dict[str, object]", first_values["llm"]), "provider": "azure"},
            "psService": {
                "auth": dict(first_auth),
                "authzBootstrapOwner": _bootstrap_owner(first_values),
                "authentik": dict(_authentik(first_values)),
                "publicUrl": _public_url(first_values),
                "service": {"type": "ClusterIP"},
            },
            "ingress": first_values["ingress"],
            "falkordb": {
                "persistence": {"durableStorageClass": {"enabled": True}},
                "browser": {"enabled": False},
            },
        },
        release=HELM_RELEASE_NAME,
    )

    deploy_ps_fixture.run_deploy("--yes", expect=0)

    # No NEW upgrade call beyond the one the first, real run already made -- the seeded release
    # (re-stating the exact same fields plus values-azure.yaml-only extras) must compare as
    # unchanged.
    assert len(_upgrade_calls(deploy_ps_fixture)) == upgrade_calls_after_first_run


def test_fresh_release_passes_the_azure_address_and_version_as_values_not_secret_keys(
    deploy_ps_fixture: DeployPsFixture,
) -> None:
    _seed(deploy_ps_fixture)

    deploy_ps_fixture.run_deploy("--yes", expect=0)

    values = deploy_ps_fixture.read_helm_release_values(HELM_RELEASE_NAME)
    assert values is not None, "helm upgrade --install was never called"
    azure = cast("dict[str, str]", _llm_values(values)["azure"])
    assert azure["apiBase"].startswith("https://")
    assert azure["apiBase"].endswith(".cognitiveservices.azure.com/")
    assert azure["apiVersion"] == "preview"


def test_changed_scopes_triggers_a_new_helm_upgrade_call(
    deploy_ps_fixture: DeployPsFixture,
) -> None:
    _seed(deploy_ps_fixture)
    deploy_ps_fixture.run_deploy("--yes", expect=0)
    first_values = deploy_ps_fixture.read_helm_release_values(HELM_RELEASE_NAME)
    assert first_values is not None
    first_auth = dict(_auth(first_values))
    upgrade_calls_after_first_run = len(_upgrade_calls(deploy_ps_fixture))
    stale_auth = dict(first_auth)
    stale_auth["scopes"] = "openid profile email"

    deploy_ps_fixture.seed_helm_release(
        {
            "llm": {"existingSecret": LLM_SECRET_NAME},
            "psService": {
                "auth": stale_auth,
                "authzBootstrapOwner": _bootstrap_owner(first_values),
                "authentik": dict(_authentik(first_values)),
                "publicUrl": _public_url(first_values),
            },
        },
        release=HELM_RELEASE_NAME,
    )

    deploy_ps_fixture.run_deploy("--yes", expect=0)

    calls = _upgrade_calls(deploy_ps_fixture)
    assert len(calls) == upgrade_calls_after_first_run + 1
    values = deploy_ps_fixture.read_helm_release_values(HELM_RELEASE_NAME)
    assert values is not None
    assert _auth(values)["scopes"] == AUTHENTIK_SCOPES


def test_fresh_release_sets_the_owner_email_as_subject_and_the_computed_issuer(
    deploy_ps_fixture: DeployPsFixture,
) -> None:
    """The owner's email is the `sub` (`sub_mode: user_username`) and the
    issuer is the one the script computes, so one deploy sets the whole bootstrap identity.
    """
    _seed(deploy_ps_fixture)

    deploy_ps_fixture.run_deploy("--yes", expect=0)

    values = deploy_ps_fixture.read_helm_release_values(HELM_RELEASE_NAME)
    assert values is not None
    assert _bootstrap_owner(values) == {
        "subject": DEFAULT_OWNER_EMAIL,
        "issuer": _auth(values)["issuer"],
    }
    assert _auth(values)["issuer"].endswith("/auth/application/o/ps-cli/")


def test_fresh_release_splits_the_authentik_urls_in_cluster_api_and_public_link(
    deploy_ps_fixture: DeployPsFixture,
) -> None:
    """PS Service calls Authentik at the in-cluster Service; only the invitee link uses
    the public host (`https://<host>/auth`, the same host the issuer names).
    """
    _seed(deploy_ps_fixture)

    deploy_ps_fixture.run_deploy("--yes", expect=0)

    values = deploy_ps_fixture.read_helm_release_values(HELM_RELEASE_NAME)
    assert values is not None
    authentik = _authentik(values)
    assert authentik["baseUrl"] == AUTHENTIK_IN_CLUSTER_BASE_URL
    issuer_host = _auth(values)["issuer"].removeprefix("https://").split("/", maxsplit=1)[0]
    assert authentik["publicUrl"] == f"https://{issuer_host}/auth"


def test_fresh_release_sets_the_public_url_to_the_https_origin_of_the_public_hostname(
    deploy_ps_fixture: DeployPsFixture,
) -> None:
    _seed(deploy_ps_fixture)

    deploy_ps_fixture.run_deploy("--yes", expect=0)

    values = deploy_ps_fixture.read_helm_release_values(HELM_RELEASE_NAME)
    assert values is not None
    issuer_host = _auth(values)["issuer"].removeprefix("https://").split("/", maxsplit=1)[0]
    assert _public_url(values) == f"https://{issuer_host}"


def test_a_release_deployed_without_a_public_url_triggers_a_new_helm_upgrade_call(
    deploy_ps_fixture: DeployPsFixture,
) -> None:
    _seed(deploy_ps_fixture)
    deploy_ps_fixture.run_deploy("--yes", expect=0)
    first_values = deploy_ps_fixture.read_helm_release_values(HELM_RELEASE_NAME)
    assert first_values is not None
    calls_after_first_run = len(_upgrade_calls(deploy_ps_fixture))
    deploy_ps_fixture.seed_helm_release(
        {
            "llm": {"existingSecret": LLM_SECRET_NAME},
            "psService": {
                "auth": dict(_auth(first_values)),
                "authzBootstrapOwner": _bootstrap_owner(first_values),
                "authentik": dict(_authentik(first_values)),
            },
        },
        release=HELM_RELEASE_NAME,
    )

    deploy_ps_fixture.run_deploy("--yes", expect=0)

    assert len(_upgrade_calls(deploy_ps_fixture)) == calls_after_first_run + 1
    values = deploy_ps_fixture.read_helm_release_values(HELM_RELEASE_NAME)
    assert values is not None
    assert _public_url(values).startswith("https://")


def test_rerun_with_a_changed_owner_email_triggers_a_new_helm_upgrade_call(
    deploy_ps_fixture: DeployPsFixture,
) -> None:
    _seed(deploy_ps_fixture)
    deploy_ps_fixture.run_deploy("--yes", expect=0)
    calls_after_first_run = len(_upgrade_calls(deploy_ps_fixture))

    deploy_ps_fixture.run_deploy("--yes", "--owner-email", "someone.else@example.test", expect=0)

    assert len(_upgrade_calls(deploy_ps_fixture)) == calls_after_first_run + 1
    values = deploy_ps_fixture.read_helm_release_values(HELM_RELEASE_NAME)
    assert values is not None
    assert _bootstrap_owner(values)["subject"] == "someone.else@example.test"


def test_a_changed_authentik_url_triggers_a_new_helm_upgrade_call(
    deploy_ps_fixture: DeployPsFixture,
) -> None:
    """The comparison covers the two new URL fields, not only auth/owner ."""
    _seed(deploy_ps_fixture)
    deploy_ps_fixture.run_deploy("--yes", expect=0)
    first_values = deploy_ps_fixture.read_helm_release_values(HELM_RELEASE_NAME)
    assert first_values is not None
    calls_after_first_run = len(_upgrade_calls(deploy_ps_fixture))
    stale = dict(_authentik(first_values))
    stale["baseUrl"] = "https://authentik.example.com"
    deploy_ps_fixture.seed_helm_release(
        {
            "llm": {"existingSecret": LLM_SECRET_NAME},
            "psService": {
                "auth": dict(_auth(first_values)),
                "authzBootstrapOwner": _bootstrap_owner(first_values),
                "authentik": stale,
                "publicUrl": _public_url(first_values),
            },
        },
        release=HELM_RELEASE_NAME,
    )

    deploy_ps_fixture.run_deploy("--yes", expect=0)

    assert len(_upgrade_calls(deploy_ps_fixture)) == calls_after_first_run + 1


def test_blank_owner_email_without_stdin_fails_naming_the_flag_before_any_az_call(
    deploy_ps_fixture: DeployPsFixture,
) -> None:
    """A blank owner email that never got answered is an actionable failure,
    not a silent omission from the release values.
    """
    config = deploy_ps_fixture.config_path
    config.write_text(
        config.read_text(encoding="utf-8").replace(
            'TLS_CONTACT_EMAIL=""', 'TLS_CONTACT_EMAIL="tls-contact@example.test"'
        ),
        encoding="utf-8",
    )
    deploy_ps_fixture.seed_subscription()

    run = deploy_ps_fixture.run_deploy("--yes", expect=1)

    assert "--owner-email" in run.stderr
    assert _upgrade_calls(deploy_ps_fixture) == []
    assert deploy_ps_fixture.read_az_log() == []


def test_blank_owner_email_is_prompted_for_interactively(
    deploy_ps_fixture: DeployPsFixture,
) -> None:
    config = deploy_ps_fixture.config_path
    config.write_text(
        config.read_text(encoding="utf-8").replace(
            'TLS_CONTACT_EMAIL=""', 'TLS_CONTACT_EMAIL="tls-contact@example.test"'
        ),
        encoding="utf-8",
    )
    deploy_ps_fixture.seed_subscription()

    run = deploy_ps_fixture.run_deploy(stdin="prompted@example.test\nY\n", expect=0)

    assert "Owner email" in run.stderr
    values = deploy_ps_fixture.read_helm_release_values(HELM_RELEASE_NAME)
    assert values is not None
    assert _bootstrap_owner(values)["subject"] == "prompted@example.test"


def test_owner_email_flag_overrides_the_config_value(deploy_ps_fixture: DeployPsFixture) -> None:
    _seed(deploy_ps_fixture)

    deploy_ps_fixture.run_deploy("--yes", "--owner-email", "flag@example.test", expect=0)

    values = deploy_ps_fixture.read_helm_release_values(HELM_RELEASE_NAME)
    assert values is not None
    assert _bootstrap_owner(values)["subject"] == "flag@example.test"


def test_invalid_owner_email_is_rejected_before_any_az_call(
    deploy_ps_fixture: DeployPsFixture,
) -> None:
    _seed(deploy_ps_fixture)

    run = deploy_ps_fixture.run_deploy("--yes", "--owner-email", "not-an-email", expect=1)

    assert "not a valid address" in run.stderr
    assert deploy_ps_fixture.read_az_log() == []

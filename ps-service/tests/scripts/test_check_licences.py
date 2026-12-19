"""Tests for `scripts/check_licences.py` and its allowlist `scripts/licence-allowlist.yaml`.

The check reads the licence of every locked runtime dependency of the shipped packages and fails
on one outside the allowlist. These tests drive the pure parts (the SPDX expression evaluation,
the licence resolution from package metadata and the report) with in-memory metadata, so they
need no network; the allowlist file itself is read from disk.
"""

from __future__ import annotations

import importlib.util
import sys
import tomllib
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

if TYPE_CHECKING:
    import types

REPO_ROOT = Path(__file__).resolve().parents[3]
SCRIPT_PATH = REPO_ROOT / "scripts" / "check_licences.py"
WORKSPACE_MEMBERS = ("ps-service", "ps-cli", "ps-test-support")


def _load_script() -> types.ModuleType:
    spec = importlib.util.spec_from_file_location("check_licences", SCRIPT_PATH)
    if spec is None or spec.loader is None:  # pragma: no cover - defensive
        message = f"could not load spec for {SCRIPT_PATH}"
        raise ImportError(message)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


licences = _load_script()

ALLOWED = frozenset({"mit", "apache-2.0", "bsd-3-clause", "lgpl-3.0-only"})
POLICY = licences.Policy(
    project_licence="EUPL-1.2",
    allowed=ALLOWED,
    aliases={
        "Apache 2.0": "Apache-2.0",
        "License :: OSI Approved :: MIT License": "MIT",
        "License :: OSI Approved :: BSD License": "BSD-2-Clause OR BSD-3-Clause",
        "License :: OSI Approved :: GNU General Public License v3 (GPLv3)": "GPL-3.0-only",
    },
    overrides={},
)


def _metadata(
    expression: str | None = None, field: str | None = None, classifiers: tuple[str, ...] = ()
) -> object:
    return licences.Metadata(expression=expression, license=field, classifiers=classifiers)


# --- SPDX expressions -------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("expression", "expected"),
    [
        pytest.param("MIT", True, id="single-allowed"),
        pytest.param("mit", True, id="ids-are-case-insensitive"),
        pytest.param("GPL-3.0-only", False, id="single-denied"),
        pytest.param("GPL-3.0-only OR MIT", True, id="or-takes-an-allowed-choice"),
        pytest.param("MIT AND GPL-3.0-only", False, id="and-needs-every-part"),
        pytest.param("(MIT OR GPL-3.0-only) AND Apache-2.0", True, id="parentheses"),
        pytest.param("MIT AND (GPL-3.0-only OR AGPL-3.0-only)", False, id="nested-denied"),
        pytest.param("Apache-2.0 WITH LLVM-exception", True, id="exception-on-allowed"),
        pytest.param("GPL-3.0-only WITH Classpath-exception-2.0", False, id="exception-on-denied"),
    ],
)
def test_an_spdx_expression_is_allowed_when_one_choice_has_only_allowed_licences(
    expression: str, *, expected: bool
) -> None:
    assert licences.is_allowed(expression, ALLOWED) is expected


@pytest.mark.parametrize(
    "text",
    ["Apache 2.0", "MIT AND", "(MIT", "MIT)", "", "Dual License", "OR MIT", "MIT WITH"],
)
def test_text_that_is_not_an_spdx_expression_is_rejected(text: str) -> None:
    assert licences.parses(text) is False
    assert licences.is_allowed(text, ALLOWED) is False


# --- Resolving the licence of one package -----------------------------------------------------


def test_the_license_expression_field_wins_over_every_other_field() -> None:
    metadata = _metadata(
        expression="Apache-2.0 OR BSD-3-Clause",
        field="GPL",
        classifiers=("License :: OSI Approved :: MIT License",),
    )

    assert licences.resolve("cryptography", metadata, POLICY) == licences.Licence(
        "Apache-2.0 OR BSD-3-Clause", "License-Expression"
    )


def test_a_license_field_is_read_through_an_alias() -> None:
    resolved = licences.resolve("aiosignal", _metadata(field="Apache 2.0"), POLICY)

    assert resolved == licences.Licence("Apache-2.0", "License")


def test_a_license_field_that_is_an_spdx_expression_is_used_as_it_is() -> None:
    resolved = licences.resolve("sniffio", _metadata(field="MIT OR Apache-2.0"), POLICY)

    assert resolved == licences.Licence("MIT OR Apache-2.0", "License")


def test_classifiers_are_mapped_and_all_must_hold_when_there_is_no_usable_field() -> None:
    metadata = _metadata(
        field="Dual License",
        classifiers=(
            "Programming Language :: Python",
            "License :: OSI Approved :: BSD License",
            "License :: OSI Approved :: MIT License",
        ),
    )

    resolved = licences.resolve("python-dateutil", metadata, POLICY)

    assert resolved == licences.Licence("(BSD-2-Clause OR BSD-3-Clause) AND MIT", "Classifier")
    assert licences.is_allowed(resolved.expression, ALLOWED)


def test_an_unknown_classifier_is_named_and_fails() -> None:
    classifier = "License :: Other/Proprietary License"

    resolved = licences.resolve("closed", _metadata(classifiers=(classifier,)), POLICY)

    assert resolved == licences.Licence(classifier, "Classifier")
    assert not licences.is_allowed(resolved.expression, ALLOWED)


def test_a_free_text_license_field_without_classifiers_is_shown_by_its_first_line() -> None:
    field = "Copyright (c) 2020 Someone\n\nPermission is hereby granted..."

    resolved = licences.resolve("odd", _metadata(field=field), POLICY)

    assert resolved == licences.Licence("Copyright (c) 2020 Someone", "License")
    assert not licences.is_allowed(resolved.expression, ALLOWED)


def test_a_blank_license_field_counts_as_missing() -> None:
    assert licences.resolve("blank", _metadata(field="  \n "), POLICY) == licences.Licence(
        "UNKNOWN", "no licence metadata"
    )


def test_a_package_without_licence_metadata_is_unknown() -> None:
    assert licences.resolve("bare", _metadata(), POLICY) == licences.Licence(
        "UNKNOWN", "no licence metadata"
    )


def test_an_override_wins_over_the_metadata() -> None:
    policy = licences.Policy(
        project_licence="EUPL-1.2",
        allowed=ALLOWED,
        aliases={},
        overrides={"bare": licences.Override("MIT", "LICENSE file in the sdist is MIT")},
    )

    assert licences.resolve("bare", _metadata(), policy) == licences.Licence(
        "MIT", "allowlist override"
    )


# --- The report -------------------------------------------------------------------------------


def test_a_dependency_outside_the_allowlist_is_reported_with_its_name_version_and_licence() -> None:
    dependencies = [
        licences.Dependency("pyjwt", "2.15.1"),
        licences.Dependency("gplthing", "1.0.0"),
        licences.Dependency("psycopg", "3.3.10"),
    ]
    metadata = {
        ("pyjwt", "2.15.1"): _metadata(expression="MIT"),
        ("gplthing", "1.0.0"): _metadata(
            classifiers=("License :: OSI Approved :: GNU General Public License v3 (GPLv3)",)
        ),
        ("psycopg", "3.3.10"): _metadata(expression="LGPL-3.0-only"),
    }
    lock_text = '[[package]]\nname = "pyjwt"\n\n[[package]]\nname = "gplthing"\n'

    findings = licences.check(dependencies, metadata.__getitem__, POLICY, lock_text)

    expected = (
        "check_licences.py: RULE licence-not-allowed: uv.lock:5: gplthing 1.0.0 is licensed "
        "GPL-3.0-only (Classifier), which is not on the allowlist. How to fix: replace the "
        "dependency, or add the licence to scripts/licence-allowlist.yaml if it is compatible "
        "with EUPL-1.2. "
        "See https://docs.mindovermachine.dev/policy-system/development/checks/#fix-a-failure."
    )
    assert [finding.render() for finding in findings] == [expected]


def test_runtime_dependencies_are_read_from_uv_export_output() -> None:
    exported = (
        "# This file was autogenerated by uv via the following command:\n"
        "#    uv export --no-dev\n"
        "aiohttp==3.13.3\n"
        "colorama==0.4.6 ; sys_platform == 'win32'\n"
        "psycopg-binary==3.3.10 ; implementation_name != 'pypy'\n"
        "-e ./ps-service\n"
    )

    assert licences.parse_export(exported) == [
        licences.Dependency("aiohttp", "3.13.3"),
        licences.Dependency("colorama", "0.4.6"),
        licences.Dependency("psycopg-binary", "3.3.10"),
    ]


def test_the_licence_fields_are_read_from_core_metadata() -> None:
    text = (
        "Metadata-Version: 2.4\n"
        "Name: fsspec\n"
        "Version: 2026.7.0\n"
        "License-Expression: BSD-3-Clause\n"
        "License-File: LICENSE\n"
        "Classifier: Programming Language :: Python\n"
        "Classifier: License :: OSI Approved :: BSD License\n"
        "\n"
        "A long description that mentions License: GPL in its body.\n"
    )

    assert licences.parse_core_metadata(text) == licences.Metadata(
        expression="BSD-3-Clause",
        license=None,
        classifiers=("Programming Language :: Python", "License :: OSI Approved :: BSD License"),
    )


def test_an_unpinned_line_in_the_export_is_an_error() -> None:
    with pytest.raises(licences.EnvironmentFailureError, match="requests>=2"):
        licences.parse_export("requests>=2\n")


# --- The allowlist file -----------------------------------------------------------------------


def test_the_allowlist_names_the_project_licence_every_shipped_package_declares() -> None:
    policy = licences.load_policy(licences.POLICY_PATH)

    assert policy.project_licence == "EUPL-1.2"
    assert "EUROPEAN UNION PUBLIC LICENCE v. 1.2" in (REPO_ROOT / "LICENSE").read_text("utf-8")
    for member in WORKSPACE_MEMBERS:
        pyproject = tomllib.loads((REPO_ROOT / member / "pyproject.toml").read_text("utf-8"))
        assert pyproject["project"]["license"] == policy.project_licence, member


def test_the_shipped_packages_are_the_workspace_members_except_the_test_support() -> None:
    root = tomllib.loads((REPO_ROOT / "pyproject.toml").read_text("utf-8"))

    assert set(licences.SHIPPED_PACKAGES) == set(root["tool"]["uv"]["workspace"]["members"]) - {
        "ps-test-support"
    }


@pytest.mark.parametrize("strong_copyleft", ["GPL-3.0-only", "AGPL-3.0-only", "GPL-2.0-or-later"])
def test_the_allowlist_admits_no_strong_copyleft_licence(strong_copyleft: str) -> None:
    policy = licences.load_policy(licences.POLICY_PATH)

    assert not licences.is_allowed(strong_copyleft, policy.allowed)


def test_every_allowlist_entry_and_override_is_well_formed() -> None:
    policy = licences.load_policy(licences.POLICY_PATH)

    assert policy.allowed
    assert all(licences.parses(identifier) for identifier in policy.allowed)
    assert all(licences.parses(expression) for expression in policy.aliases.values())
    for name, override in policy.overrides.items():
        assert licences.parses(override.expression), name
        assert override.reason.strip(), name


def test_an_allowlist_without_a_reason_on_an_override_is_refused(tmp_path: Path) -> None:
    path = tmp_path / "allowlist.yaml"
    path.write_text(
        "project-licence: EUPL-1.2\nallowed: [MIT]\naliases: {}\n"
        "overrides:\n  thing:\n    licence: MIT\n",
        encoding="utf-8",
    )

    with pytest.raises(licences.EnvironmentFailureError, match="thing"):
        licences.load_policy(path)

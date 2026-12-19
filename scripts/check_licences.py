"""Check the licence of every locked runtime dependency of the shipped packages.

The shipped packages are `ps-service` and `ps-cli`. Their runtime dependencies are read from
`uv.lock` through `uv export`, for every platform, so a dependency installed only on Windows is
checked too. The licence of each locked version is read from the core metadata that PyPI serves
for its files, in this order:

1. an entry in `overrides` of the allowlist, for a package whose metadata is wrong or missing;
2. the `License-Expression` field (an SPDX expression);
3. the `License` field, through `aliases` of the allowlist or as it is when it is an SPDX
   expression;
4. the `License ::` classifiers, through `aliases`; every classifier must hold.

A dependency passes when its SPDX expression has a choice whose licences are all in `allowed` of
`scripts/licence-allowlist.yaml`. Anything else, an unknown licence included, is a finding.

Usage: `uv run python scripts/check_licences.py`

Exit codes: 0 clean, 1 at least one finding, 2 usage or environment error.
"""

from __future__ import annotations

import argparse
import email.parser
import json
import re
import shutil
import subprocess
import sys
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, cast

import yaml

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator, Mapping, Sequence

EXIT_CLEAN = 0
EXIT_FINDINGS = 1
EXIT_ERROR = 2

REPO_ROOT = Path(__file__).resolve().parents[1]
POLICY_PATH = REPO_ROOT / "scripts" / "licence-allowlist.yaml"
LOCK_FILE = "uv.lock"
SHIPPED_PACKAGES = ("ps-service", "ps-cli")
PYPI_URL = "https://pypi.org/pypi/{name}/{version}/json"
USER_AGENT = "policy-system-licence-check"
HTTP_TIMEOUT_SECONDS = 30.0
UV_TIMEOUT_SECONDS = 120.0
FETCH_WORKERS = 8
CLASSIFIER_PREFIX = "License ::"
RULE = "licence-not-allowed"
_GUIDE = "See https://docs.mindovermachine.dev/policy-system/development/checks/#fix-a-failure."

_PINNED = re.compile(r"^(?P<name>[A-Za-z0-9][A-Za-z0-9._-]*)==(?P<version>[^\s;]+)")
_TOKEN = re.compile(r"\(|\)|[^\s()]+")
_IDENTIFIER = re.compile(r"^[A-Za-z0-9][A-Za-z0-9.+-]*$")
_OPERATORS = frozenset({"AND", "OR", "WITH"})


class EnvironmentFailureError(Exception):
    """The check could not run: uv, PyPI or the allowlist failed."""


class _SyntaxError(Exception):
    """The text is not an SPDX license expression."""


@dataclass(frozen=True, slots=True)
class Override:
    """The licence of one package, set by hand because its metadata is wrong or missing.

    Attributes:
        expression: The SPDX expression that applies.
        reason: Where the licence was read and why the metadata cannot be used.
    """

    expression: str
    reason: str


@dataclass(frozen=True, slots=True)
class Policy:
    """The parsed allowlist.

    Attributes:
        project_licence: The SPDX id of the project licence the allowlist is derived from.
        allowed: The allowed SPDX ids, lower-cased.
        aliases: A non-SPDX `License` field or a `License ::` classifier mapped to SPDX.
        overrides: A package name mapped to the licence that applies to it.
    """

    project_licence: str
    allowed: frozenset[str]
    aliases: Mapping[str, str]
    overrides: Mapping[str, Override]


@dataclass(frozen=True, slots=True)
class Metadata:
    """The licence fields of one release on PyPI.

    Attributes:
        expression: `License-Expression`, or None.
        license: `License`, or None.
        classifiers: All trove classifiers of the release.
    """

    expression: str | None
    license: str | None
    classifiers: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class Licence:
    """The licence a package resolves to, and the metadata it was read from.

    Attributes:
        expression: The licence, ideally an SPDX expression; otherwise the text found.
        source: The field it was read from.
    """

    expression: str
    source: str


@dataclass(frozen=True, slots=True)
class Dependency:
    """A locked runtime dependency.

    Attributes:
        name: The distribution name as `uv export` prints it.
        version: The locked version.
    """

    name: str
    version: str


@dataclass(frozen=True, slots=True)
class Finding:
    """A dependency whose licence is not on the allowlist.

    Attributes:
        dependency: The dependency.
        licence: What its licence resolved to.
        line: The line of its entry in `uv.lock`, or 1 when it is not found.
        project_licence: The project licence, for the fix hint.
    """

    dependency: Dependency
    licence: Licence
    line: int
    project_licence: str

    def render(self) -> str:
        """Format the finding as one report line.

        Returns:
            The line printed for this finding.
        """
        return (
            f"check_licences.py: RULE {RULE}: {LOCK_FILE}:{self.line}: "
            f"{self.dependency.name} {self.dependency.version} is licensed "
            f"{self.licence.expression} ({self.licence.source}), which is not on the allowlist. "
            "How to fix: replace the dependency, or add the licence to "
            f"scripts/licence-allowlist.yaml if it is compatible with {self.project_licence}. "
            f"{_GUIDE}"
        )


# --- SPDX expressions -------------------------------------------------------------------------


class _Parser:
    """Recursive-descent evaluation of an SPDX expression against an allowlist.

    `expression := term (OR term)*`, `term := factor (AND factor)*`,
    `factor := "(" expression ")" | identifier [WITH identifier]`. An exception (`WITH`) only
    adds permissions, so a licence with an exception is allowed when the licence is.
    """

    def __init__(self, text: str, allowed: frozenset[str]) -> None:
        self._tokens = _TOKEN.findall(text)
        self._position = 0
        self._allowed = allowed

    def evaluate(self) -> bool:
        if not self._tokens:
            raise _SyntaxError
        result = self._expression()
        if self._position != len(self._tokens):
            raise _SyntaxError
        return result

    def _peek(self) -> str | None:
        if self._position < len(self._tokens):
            return self._tokens[self._position]
        return None

    def _take(self) -> str:
        lexeme = self._peek()
        if lexeme is None:
            raise _SyntaxError
        self._position += 1
        return lexeme

    def _expression(self) -> bool:
        results = [self._term()]
        while self._peek() == "OR":
            self._take()
            results.append(self._term())
        return any(results)

    def _term(self) -> bool:
        results = [self._factor()]
        while self._peek() == "AND":
            self._take()
            results.append(self._factor())
        return all(results)

    def _factor(self) -> bool:
        lexeme = self._take()
        if lexeme == "(":
            result = self._expression()
            if self._take() != ")":
                raise _SyntaxError
            return result
        identifier = self._identifier(lexeme)
        if self._peek() == "WITH":
            self._take()
            self._identifier(self._take())
        return identifier.lower() in self._allowed

    @staticmethod
    def _identifier(lexeme: str) -> str:
        if lexeme in _OPERATORS or _IDENTIFIER.match(lexeme) is None:
            raise _SyntaxError
        return lexeme


def parses(text: str) -> bool:
    """Tell whether `text` is an SPDX license expression.

    Args:
        text: The text to parse.

    Returns:
        True when it parses.
    """
    try:
        _Parser(text, frozenset()).evaluate()
    except _SyntaxError:
        return False
    return True


def is_allowed(expression: str, allowed: frozenset[str]) -> bool:
    """Tell whether an SPDX expression has a choice whose licences are all allowed.

    Args:
        expression: The SPDX expression.
        allowed: The allowed SPDX ids, lower-cased.

    Returns:
        True when allowed; False also when `expression` is not an SPDX expression.
    """
    try:
        return _Parser(expression, allowed).evaluate()
    except _SyntaxError:
        return False


# --- Resolving a licence ----------------------------------------------------------------------


def _first_line(text: str | None) -> str:
    lines = (text or "").strip().splitlines()
    return lines[0].strip() if lines else ""


def _from_classifiers(classifiers: Sequence[str], policy: Policy) -> Licence | None:
    parts = [policy.aliases.get(c, c) for c in classifiers if c.startswith(CLASSIFIER_PREFIX)]
    if not parts:
        return None
    if len(parts) == 1:
        return Licence(parts[0], "Classifier")
    return Licence(" AND ".join(f"({p})" if " " in p else p for p in parts), "Classifier")


def resolve(name: str, metadata: Metadata, policy: Policy) -> Licence:
    """Read the licence of one package from its metadata.

    Args:
        name: The distribution name.
        metadata: Its licence fields.
        policy: The allowlist, for its aliases and overrides.

    Returns:
        The licence and the field it was read from.
    """
    override = policy.overrides.get(name)
    if override is not None:
        return Licence(override.expression, "allowlist override")
    if metadata.expression and metadata.expression.strip():
        return Licence(metadata.expression.strip(), "License-Expression")
    field = _first_line(metadata.license)
    if field and (field in policy.aliases or parses(field)):
        return Licence(policy.aliases.get(field, field), "License")
    from_classifiers = _from_classifiers(metadata.classifiers, policy)
    if from_classifiers is not None:
        return from_classifiers
    return Licence(field, "License") if field else Licence("UNKNOWN", "no licence metadata")


def _lock_line(lock_text: str, name: str) -> int:
    marker = f'name = "{name}"'
    for number, line in enumerate(lock_text.splitlines(), start=1):
        if line.strip() == marker:
            return number
    return 1


def check(
    dependencies: Sequence[Dependency],
    fetch: Callable[[tuple[str, str]], Metadata],
    policy: Policy,
    lock_text: str,
) -> list[Finding]:
    """Resolve and check the licence of every dependency.

    Args:
        dependencies: The locked runtime dependencies.
        fetch: Returns the metadata of a `(name, version)` release.
        policy: The allowlist.
        lock_text: The text of `uv.lock`, to point each finding at its entry.

    Returns:
        One finding per dependency whose licence is not allowed, in the order given.
    """
    findings: list[Finding] = []
    for dependency in dependencies:
        metadata = fetch((dependency.name, dependency.version))
        licence = resolve(dependency.name, metadata, policy)
        if not is_allowed(licence.expression, policy.allowed):
            line = _lock_line(lock_text, dependency.name)
            findings.append(Finding(dependency, licence, line, policy.project_licence))
    return findings


# --- Inputs -----------------------------------------------------------------------------------


def _string_map(node: object, label: str) -> dict[str, object]:
    if node is None:
        return {}
    if not isinstance(node, dict):
        message = f"{label} must be a mapping"
        raise EnvironmentFailureError(message)
    return {str(key): value for key, value in cast("dict[object, object]", node).items()}


def load_policy(path: Path) -> Policy:
    """Parse the allowlist file.

    Args:
        path: The YAML file.

    Returns:
        The parsed allowlist.

    Raises:
        EnvironmentFailureError: When the file is malformed or an override has no reason.
    """
    document = _string_map(yaml.safe_load(path.read_text(encoding="utf-8")), str(path))
    allowed = document.get("allowed")
    if not isinstance(allowed, list) or not allowed:
        message = f"{path}: `allowed` must be a non-empty list"
        raise EnvironmentFailureError(message)
    aliases = {
        key: str(value) for key, value in _string_map(document.get("aliases"), "aliases").items()
    }
    overrides: dict[str, Override] = {}
    for name, entry in _string_map(document.get("overrides"), "overrides").items():
        fields = _string_map(entry, f"override {name}")
        expression, reason = str(fields.get("licence", "")), str(fields.get("reason", ""))
        if not expression.strip() or not reason.strip():
            message = f"{path}: override {name} needs a `licence` and a `reason`"
            raise EnvironmentFailureError(message)
        overrides[name] = Override(expression, reason)
    return Policy(
        project_licence=str(document.get("project-licence", "")),
        allowed=frozenset(str(item).lower() for item in cast("list[object]", allowed)),
        aliases=aliases,
        overrides=overrides,
    )


def parse_export(text: str) -> list[Dependency]:
    """Read the pinned requirements that `uv export --format requirements-txt` printed.

    Args:
        text: The export, without hashes.

    Returns:
        One dependency per pinned line, in order. Comments and editable lines are skipped.

    Raises:
        EnvironmentFailureError: When a requirement line is not pinned with `==`.
    """
    dependencies: list[Dependency] = []
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith(("#", "-e ")):
            continue
        match = _PINNED.match(line)
        if match is None:
            message = f"uv export printed a requirement that is not pinned: {line}"
            raise EnvironmentFailureError(message)
        dependencies.append(Dependency(match["name"], match["version"]))
    return dependencies


def _locked_runtime_dependencies(root: Path) -> list[Dependency]:
    uv = shutil.which("uv")
    if uv is None:
        message = "uv is not on PATH"
        raise EnvironmentFailureError(message)
    found: dict[str, Dependency] = {}
    for package in SHIPPED_PACKAGES:
        command = [
            uv, "export", "--frozen", "--no-dev", "--no-emit-workspace", "--package", package,
            "--format", "requirements-txt", "--no-hashes", "--no-header", "--no-annotate",
        ]  # fmt: skip
        try:
            completed = subprocess.run(  # noqa: S603 - fixed argument list, uv from PATH
                command,
                cwd=root,
                check=True,
                capture_output=True,
                text=True,
                timeout=UV_TIMEOUT_SECONDS,
            )
        except (OSError, subprocess.SubprocessError) as error:
            message = f"uv export --package {package} failed: {error}"
            raise EnvironmentFailureError(message) from error
        for dependency in parse_export(completed.stdout):
            found.setdefault(dependency.name, dependency)
    return sorted(found.values(), key=lambda dependency: dependency.name)


def parse_core_metadata(text: str) -> Metadata:
    """Read the licence fields of a distribution's core metadata (`METADATA`).

    Args:
        text: The core metadata, in its email-header format.

    Returns:
        The licence fields.
    """
    message = email.parser.HeaderParser().parsestr(text)
    return Metadata(
        expression=message.get("License-Expression") or None,
        license=message.get("License") or None,
        classifiers=tuple(message.get_all("Classifier") or ()),
    )


def _get(url: str, accept: str) -> bytes:
    request = urllib.request.Request(  # noqa: S310 - https URL from PyPI
        url, headers={"User-Agent": USER_AGENT, "Accept": accept}
    )
    with urllib.request.urlopen(request, timeout=HTTP_TIMEOUT_SECONDS) as response:  # noqa: S310 - https URL from PyPI
        return cast("bytes", response.read())


def _fetch_from_pypi(release: tuple[str, str]) -> Metadata:
    """Read the licence fields of one release from PyPI.

    The core metadata of a file of the release (served next to it, PEP 658) is what the package
    declares. The JSON summary is used only when no file has it: the summary is taken from one
    uploaded file and can lack fields that the wheel declares.
    """
    name, version = release
    try:
        payload = _string_map(
            json.loads(_get(PYPI_URL.format(name=name, version=version), "application/json")),
            f"PyPI release {name} {version}",
        )
        files = cast("list[dict[str, object]]", payload.get("urls") or [])
        with_metadata = [f for f in files if f.get("core-metadata")]
        with_metadata.sort(key=lambda f: f.get("packagetype") != "bdist_wheel")
        if with_metadata:
            text = _get(f"{with_metadata[0]['url']}.metadata", "text/plain")
            return parse_core_metadata(text.decode("utf-8"))
    except (OSError, ValueError, urllib.error.URLError) as error:
        message = f"PyPI metadata of {name} {version} could not be read: {error}"
        raise EnvironmentFailureError(message) from error
    info = _string_map(payload.get("info"), f"PyPI info of {name}")
    classifiers = info.get("classifiers")
    return Metadata(
        expression=cast("str | None", info.get("license_expression")) or None,
        license=cast("str | None", info.get("license")) or None,
        classifiers=tuple(str(c) for c in cast("list[object]", classifiers or [])),
    )


def _prefetch(dependencies: Sequence[Dependency]) -> Iterator[tuple[tuple[str, str], Metadata]]:
    releases = [(dependency.name, dependency.version) for dependency in dependencies]
    with ThreadPoolExecutor(max_workers=FETCH_WORKERS) as pool:
        yield from zip(releases, pool.map(_fetch_from_pypi, releases), strict=True)


def main(argv: Sequence[str] | None = None) -> int:
    """Run the check against the repository and print one line per finding.

    Args:
        argv: Command-line arguments; none are accepted.

    Returns:
        The exit code.
    """
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else None)
    parser.parse_args(argv)
    try:
        policy = load_policy(POLICY_PATH)
        dependencies = _locked_runtime_dependencies(REPO_ROOT)
        metadata = dict(_prefetch(dependencies))
        lock_text = (REPO_ROOT / LOCK_FILE).read_text(encoding="utf-8")
        findings = check(dependencies, metadata.__getitem__, policy, lock_text)
    except EnvironmentFailureError as error:
        sys.stderr.write(f"check_licences.py: {error}\n")
        return EXIT_ERROR
    for finding in findings:
        sys.stdout.write(finding.render() + "\n")
    if findings:
        return EXIT_FINDINGS
    sys.stdout.write(
        f"check_licences.py: {len(dependencies)} runtime dependencies of "
        f"{', '.join(SHIPPED_PACKAGES)} carry licences on the allowlist\n"
    )
    return EXIT_CLEAN


if __name__ == "__main__":
    sys.exit(main())

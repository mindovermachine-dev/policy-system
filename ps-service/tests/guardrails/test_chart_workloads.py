"""Chart workload guard: every rendered workload container declares its probes, resources and
hardening baseline.

The chart is rendered with the real `helm` for the default values and with
`authentik.enabled=true`, so the Authentik subchart's server and worker are held to the same
rules as the chart's own workloads. Rendering needs `helm` and the packaged subchart
(`helm dependency build charts/policy-system`, or `gh insitu run post-create-deps`); without
them this guard fails, and never skips, because a guard that silently does not run proves
nothing. The values passed are dummies that only satisfy the chart's render-time guards; no
credentials, no cluster, no network.

Rules, for the main containers of every Deployment, StatefulSet, DaemonSet, Job and CronJob:

- Deployment, StatefulSet and DaemonSet containers declare a `readinessProbe`, and a
  `startupProbe` if and only if they declare a `livenessProbe`.
- Every main container sets `resources.requests.cpu`, `resources.requests.memory` and
  `resources.limits.memory`.

Hardening baseline, checked on the default, eval, azure and non-azure renders:

- Every pod of a workload the chart owns (`helm.sh/chart: policy-system-*`) sets
  `automountServiceAccountToken: false`, and every container and init container of it sets
  `allowPrivilegeEscalation: false`, `capabilities.drop: [ALL]` with no `capabilities.add`,
  `seccompProfile.type: RuntimeDefault`, `runAsNonRoot: true` and `readOnlyRootFilesystem: true`.
- The Authentik server and worker, from the subchart, set the same fields except
  `readOnlyRootFilesystem`, which upstream does not support, and the token, which the subchart
  mounts only for a service account of its own.
- A container may differ only through an entry in `SECURITY_EXCEPTIONS`, which names the
  component, the container, the field and the reason. An entry that no render uses, or that has no
  reason, fails the guard.

Exemptions, each with its reason:

- Job and CronJob containers are exempt from the probe rule: they run to completion, nothing
  routes traffic to them, so readiness gates nothing, and a liveness restart would only rerun
  the work.
- Plain init containers are exempt from both rules: they run once, to completion, before any
  main container starts. An init container with `restartPolicy: Always` (a native sidecar)
  runs for the pod's whole life, so it is a main container here.
"""

from __future__ import annotations

import functools
import io
import shutil
import tarfile
from typing import TYPE_CHECKING, Any, NamedTuple, cast

import pytest
import yaml

from guardrails.chart_render import (
    CHART_DIR,
    ChartGuardSetupError,
    render,
    require_helm,
    require_subchart_archives,
)

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence
    from pathlib import Path

BASE_VALUES = ("llm.provider=ollama", "psService.localTestBypass.enabled=true")
PLACEHOLDER_VALUES = (
    "llm.azure.apiKey=placeholder-api-key",
    "llm.azure.apiBase=https://llm.example.invalid",
    "psService.localTestBypass.enabled=true",
)
"""Settings the profile files need to render: credentials and auth the chart otherwise refuses."""


class Profile(NamedTuple):
    """A render of the chart: `--set` values and the values files under the chart, in order."""

    values: tuple[str, ...]
    values_files: tuple[str, ...] = ()


PROFILES: Mapping[str, Profile] = {
    "default": Profile(BASE_VALUES),
    "authentik": Profile((*BASE_VALUES, "authentik.enabled=true")),
    "eval": Profile(PLACEHOLDER_VALUES, ("values-eval.yaml",)),
    "azure": Profile(PLACEHOLDER_VALUES, ("values-azure.yaml",)),
    "non-azure": Profile(PLACEHOLDER_VALUES, ("values-non-azure.yaml",)),
}

WORKLOAD_KINDS = frozenset({"Deployment", "StatefulSet", "DaemonSet", "Job", "CronJob"})
"""Kinds whose pods the guard checks; every other rendered kind runs no container."""

PROBED_KINDS = frozenset({"Deployment", "StatefulSet", "DaemonSet"})
"""Long-running kinds: they serve traffic and must say when they are ready.

A startup probe only holds the liveness probe back during a slow start, so it is required with
a liveness probe; without one it can only kill a slow start (a half-initialised data directory,
a recovery that never finishes), so it is refused alone.
"""

REQUIRED_RESOURCES = ("requests.cpu", "requests.memory", "limits.memory")
"""Resource fields every main container sets: what the scheduler reserves, and the memory cap."""

NO_WORKLOAD = "no Deployment, StatefulSet, DaemonSet, Job or CronJob rendered"

CHART_LABEL = "helm.sh/chart"
CHART_OWNED_PREFIX = "policy-system-"
COMPONENT_LABEL = "app.kubernetes.io/component"
SUBCHART_COMPONENTS = frozenset({"server", "worker"})
"""Components of the Authentik subchart held to the baseline as far as its values expose it."""

BASELINE: Mapping[str, object] = {
    "allowPrivilegeEscalation": False,
    "capabilities.drop": ["ALL"],
    "capabilities.add": None,
    "seccompProfile.type": "RuntimeDefault",
    "runAsNonRoot": True,
    "readOnlyRootFilesystem": True,
}
"""Each `securityContext` field of the baseline and the value it must have (None: absent)."""

SUBCHART_EXEMPT_FIELDS = frozenset({"readOnlyRootFilesystem"})
"""Not required of the Authentik server and worker: upstream does not support a read-only root."""

SECURITY_EXCEPTIONS: Mapping[tuple[str, str], Mapping[str, str]] = {
    ("falkordb", "falkordb-data-owner"): {
        "runAsNonRoot": (
            "hands the data volume to the server's uid 999 before it starts; data written by an "
            "older, root-run image or moved into redis-data-*.rdb is owned by root"
        ),
        "capabilities.add": (
            "CHOWN to change the owner, DAC_READ_SEARCH to walk directories the server made "
            "private; every other capability is dropped"
        ),
    },
}
"""Containers that differ from the baseline: `(component, container)` to `{field: reason}`."""

BUILD_HINT_FRAGMENT = "helm dependency build charts/policy-system"


class WorkloadCheck(NamedTuple):
    """What the guard looked at and what it found wrong.

    Attributes:
        checked: `(<Kind>/<name>, <container>)` for every main container the rules ran on.
        problems: One line per violation; holds the no-workload problem when `checked` is empty.
    """

    checked: frozenset[tuple[str, str]]
    problems: list[str]


def _workload_problems(documents: Sequence[Mapping[str, Any]]) -> WorkloadCheck:
    """Hold each main container of each workload in `documents` to the probe and resource rules."""
    checked: set[tuple[str, str]] = set()
    problems: list[str] = []
    for document in documents:
        kind = str(document.get("kind"))
        if kind not in WORKLOAD_KINDS:
            continue
        workload = f"{kind}/{document['metadata']['name']}"
        for container in _main_containers(_pod_spec(document)):
            name = str(container["name"])
            checked.add((workload, name))
            prefix = f"{workload} container {name}"
            if kind in PROBED_KINDS:
                problems.extend(f"{prefix}: {p}" for p in _probe_problems(container))
            problems.extend(f"{prefix}: {p}" for p in _resource_problems(container))
    if not checked:
        problems.append(NO_WORKLOAD)
    return WorkloadCheck(frozenset(checked), problems)


def _security_problems(documents: Sequence[Mapping[str, Any]]) -> WorkloadCheck:
    """Hold each container of each chart-owned or Authentik workload to the hardening baseline."""
    checked: set[tuple[str, str]] = set()
    problems: list[str] = []
    for document in documents:
        kind = str(document.get("kind"))
        if kind not in WORKLOAD_KINDS:
            continue
        chart = str(_field(_field(document, "metadata"), "labels").get(CHART_LABEL, ""))
        pod_spec = _pod_spec(document)
        component = str(_pod_labels(document).get(COMPONENT_LABEL, ""))
        owned = chart.startswith(CHART_OWNED_PREFIX)
        if not owned and component not in SUBCHART_COMPONENTS:
            continue
        workload = f"{kind}/{document['metadata']['name']}"
        if owned and pod_spec.get("automountServiceAccountToken") is not False:
            problems.append(
                f"{workload}: service-account-token-mounted — "
                "automountServiceAccountToken is not false"
            )
        containers = cast("list[Mapping[str, Any]]", pod_spec.get("containers") or [])
        init_containers = cast("list[Mapping[str, Any]]", pod_spec.get("initContainers") or [])
        for container in [*init_containers, *containers] if owned else containers:
            name = str(container["name"])
            checked.add((component, name))
            exempt = set(SECURITY_EXCEPTIONS.get((component, name), {}))
            if not owned:
                exempt |= SUBCHART_EXEMPT_FIELDS
            problems.extend(
                f"{workload} container {name}: {problem}"
                for problem in _baseline_problems(_field(container, "securityContext"), exempt)
            )
    if not checked:
        problems.append(NO_WORKLOAD)
    return WorkloadCheck(frozenset(checked), problems)


def _baseline_problems(context: Mapping[str, Any], exempt: set[str]) -> list[str]:
    problems: list[str] = []
    for path, expected in BASELINE.items():
        if path in exempt:
            continue
        section, _, key = path.rpartition(".")
        actual: object = (_field(context, section) if section else context).get(key)
        if actual != expected:
            want = "absent" if expected is None else repr(expected)
            problems.append(
                f"security-baseline — securityContext.{path} is {actual!r}, must be {want}"
            )
    return problems


def _exception_problems(rendered: set[tuple[str, str]]) -> list[str]:
    """Return one line per exception entry that no render uses, or that has an empty reason."""
    problems: list[str] = []
    for (component, name), fields in SECURITY_EXCEPTIONS.items():
        entry = f"exception {component}/{name}"
        if (component, name) not in rendered:
            problems.append(f"{entry}: no render has this container")
        problems.extend(
            f"{entry}: field {field} has no reason"
            for field, reason in fields.items()
            if not reason.strip()
        )
        problems.extend(
            f"{entry}: {field} is not a baseline field" for field in fields if field not in BASELINE
        )
    return problems


def _pod_labels(document: Mapping[str, Any]) -> Mapping[str, Any]:
    spec = _field(document, "spec")
    if document.get("kind") == "CronJob":
        spec = _field(_field(spec, "jobTemplate"), "spec")
    return _field(_field(_field(spec, "template"), "metadata"), "labels")


def _field(mapping: Mapping[str, Any], key: str) -> Mapping[str, Any]:
    """Return `mapping[key]` when it is a mapping, else an empty one (absent or null)."""
    value: object = mapping.get(key)
    # `isinstance` narrows only to `dict[Unknown, Unknown]`; a rendered manifest has string keys.
    return cast("Mapping[str, Any]", value) if isinstance(value, dict) else {}


def _pod_spec(document: Mapping[str, Any]) -> Mapping[str, Any]:
    spec = _field(document, "spec")
    if document.get("kind") == "CronJob":
        spec = _field(_field(spec, "jobTemplate"), "spec")
    return _field(_field(spec, "template"), "spec")


def _main_containers(pod_spec: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    """Return the containers that run for the pod's life: `containers` and native sidecars."""
    # The Kubernetes pod spec defines `containers` and `initContainers` as lists of container
    # mappings; `helm template` has already rendered them, so the cast states that schema.
    containers = cast("list[Mapping[str, Any]]", pod_spec.get("containers") or [])
    init_containers = cast("list[Mapping[str, Any]]", pod_spec.get("initContainers") or [])
    sidecars = [c for c in init_containers if c.get("restartPolicy") == "Always"]
    return [*containers, *sidecars]


def _probe_problems(container: Mapping[str, Any]) -> list[str]:
    readiness, liveness, startup = (
        bool(container.get(probe)) for probe in ("readinessProbe", "livenessProbe", "startupProbe")
    )
    problems: list[str] = []
    if not readiness:
        problems.append("readiness-probe-missing — no readinessProbe")
    if liveness and not startup:
        problems.append("liveness-without-startup-probe — livenessProbe without startupProbe")
    if startup and not liveness:
        problems.append("startup-without-liveness-probe — startupProbe without livenessProbe")
    return problems


def _resource_problems(container: Mapping[str, Any]) -> list[str]:
    resources = _field(container, "resources")
    problems: list[str] = []
    for field in REQUIRED_RESOURCES:
        section, key = field.split(".")
        value: object = _field(resources, section).get(key)
        if value is None or not str(value).strip():
            problems.append(f"resource-missing — resources.{field} not set")
    return problems


@functools.cache
def _rendered(profile: str) -> tuple[dict[str, Any], ...]:
    helm = require_helm()
    require_subchart_archives(CHART_DIR)
    values, values_files = PROFILES[profile]
    files = [CHART_DIR / name for name in values_files]
    return tuple(render(helm, CHART_DIR, values, values_files=files))


def _container(
    name: str = "app",
    *,
    probes: Sequence[str] = ("readinessProbe",),
    resources: Mapping[str, Mapping[str, str]] | None = None,
    restart_policy: str | None = None,
) -> dict[str, Any]:
    container: dict[str, Any] = {"name": name}
    for probe in probes:
        container[probe] = {"httpGet": {"path": "/readyz", "port": 8080}}
    container["resources"] = (
        {"requests": {"cpu": "100m", "memory": "128Mi"}, "limits": {"memory": "256Mi"}}
        if resources is None
        else resources
    )
    if restart_policy is not None:
        container["restartPolicy"] = restart_policy
    return container


def _workload(
    kind: str,
    containers: Sequence[Mapping[str, Any]],
    *,
    name: str = "web",
    init_containers: Sequence[Mapping[str, Any]] = (),
) -> dict[str, Any]:
    pod_spec: dict[str, Any] = {"containers": list(containers)}
    if init_containers:
        pod_spec["initContainers"] = list(init_containers)
    template = {"spec": pod_spec}
    spec: dict[str, Any] = (
        {"jobTemplate": {"spec": {"template": template}}}
        if kind == "CronJob"
        else {"template": template}
    )
    return {"kind": kind, "metadata": {"name": name}, "spec": spec}


def _tmp_chart(tmp_path: Path) -> Path:
    chart = tmp_path / "chart"
    chart.mkdir()
    for name in ("Chart.yaml", "Chart.lock"):
        shutil.copy(CHART_DIR / name, chart / name)
    return chart


def _authentik_lock_version() -> str:
    lock = yaml.safe_load((CHART_DIR / "Chart.lock").read_text(encoding="utf-8"))
    return next(d["version"] for d in lock["dependencies"] if d["name"] == "authentik")


def _hardened(name: str = "app", **overrides: object) -> dict[str, Any]:
    """A container whose securityContext meets the baseline, with `overrides` (None removes)."""
    context: dict[str, Any] = {
        "allowPrivilegeEscalation": False,
        "capabilities": {"drop": ["ALL"]},
        "seccompProfile": {"type": "RuntimeDefault"},
        "runAsNonRoot": True,
        "readOnlyRootFilesystem": True,
    }
    for key, value in overrides.items():
        if value is None:
            context.pop(key, None)
        else:
            context[key] = value
    return {"name": name, "securityContext": context}


def _owned(
    containers: Sequence[Mapping[str, Any]],
    *,
    component: str = "web",
    chart: str = "policy-system-1.0.0",
    init_containers: Sequence[Mapping[str, Any]] = (),
    automount: object = False,
) -> dict[str, Any]:
    """A Deployment labelled with `chart` whose pod template has `component`."""
    document = _workload("Deployment", containers, init_containers=init_containers)
    document["metadata"]["labels"] = {CHART_LABEL: chart}
    template = document["spec"]["template"]
    template["metadata"] = {"labels": {COMPONENT_LABEL: component}}
    if automount is not None:
        template["spec"]["automountServiceAccountToken"] = automount
    return document


# --- the rules on synthetic manifests ---


def test_a_deployment_without_probes_is_reported() -> None:
    result = _workload_problems([_workload("Deployment", [_container(probes=())])])

    assert result.problems == [
        "Deployment/web container app: readiness-probe-missing — no readinessProbe"
    ]


def test_a_deployment_with_liveness_but_no_startup_probe_is_reported() -> None:
    container = _container(probes=("readinessProbe", "livenessProbe"))

    result = _workload_problems([_workload("Deployment", [container])])

    assert result.problems == [
        (
            "Deployment/web container app: liveness-without-startup-probe — "
            "livenessProbe without startupProbe"
        )
    ]


def test_a_deployment_with_a_startup_probe_but_no_liveness_probe_is_reported() -> None:
    container = _container(probes=("readinessProbe", "startupProbe"))

    result = _workload_problems([_workload("Deployment", [container])])

    assert result.problems == [
        (
            "Deployment/web container app: startup-without-liveness-probe — "
            "startupProbe without livenessProbe"
        )
    ]


def test_a_readiness_only_deployment_passes() -> None:
    result = _workload_problems([_workload("Deployment", [_container()])])

    assert result.problems == []
    assert result.checked == {("Deployment/web", "app")}


def test_a_deployment_with_readiness_liveness_and_startup_probes_passes() -> None:
    container = _container(probes=("readinessProbe", "livenessProbe", "startupProbe"))

    result = _workload_problems([_workload("Deployment", [container])])

    assert result.problems == []


def test_a_job_without_probes_passes() -> None:
    result = _workload_problems([_workload("Job", [_container(probes=())], name="migrate")])

    assert result.problems == []
    assert result.checked == {("Job/migrate", "app")}


def test_an_init_container_without_resources_passes() -> None:
    init = _container("wait", probes=(), resources={})

    result = _workload_problems([_workload("Deployment", [_container()], init_containers=[init])])

    assert result.problems == []
    assert result.checked == {("Deployment/web", "app")}


@pytest.mark.parametrize("field", REQUIRED_RESOURCES)
def test_a_main_container_missing_a_resource_field_is_reported(field: str) -> None:
    section, key = field.split(".")
    resources = {"requests": {"cpu": "100m", "memory": "128Mi"}, "limits": {"memory": "256Mi"}}
    del resources[section][key]

    result = _workload_problems([_workload("Deployment", [_container(resources=resources)])])

    assert result.problems == [
        f"Deployment/web container app: resource-missing — resources.{field} not set"
    ]


def test_an_empty_resource_value_is_reported() -> None:
    resources = {"requests": {"cpu": "", "memory": "128Mi"}, "limits": {"memory": "256Mi"}}

    result = _workload_problems([_workload("Deployment", [_container(resources=resources)])])

    assert result.problems == [
        "Deployment/web container app: resource-missing — resources.requests.cpu not set"
    ]


def test_a_job_container_without_resources_is_reported() -> None:
    job = _workload("Job", [_container(probes=(), resources={})], name="migrate")

    result = _workload_problems([job])

    assert result.problems == [
        f"Job/migrate container app: resource-missing — resources.{field} not set"
        for field in REQUIRED_RESOURCES
    ]


@pytest.mark.parametrize("kind", ["StatefulSet", "DaemonSet"])
def test_statefulset_and_daemonset_are_held_to_the_probe_rules(kind: str) -> None:
    result = _workload_problems([_workload(kind, [_container(probes=())])])

    assert result.problems == [
        f"{kind}/web container app: readiness-probe-missing — no readinessProbe"
    ]


def test_a_cronjob_and_a_statefulset_and_a_daemonset_are_checked() -> None:
    documents = [
        _workload("CronJob", [_container("tick", probes=())], name="nightly"),
        _workload("StatefulSet", [_container("db")], name="store"),
        _workload("DaemonSet", [_container("agent")], name="node"),
        {"kind": "Service", "metadata": {"name": "web"}, "spec": {}},
    ]

    result = _workload_problems(documents)

    assert result.problems == []
    assert result.checked == {
        ("CronJob/nightly", "tick"),
        ("StatefulSet/store", "db"),
        ("DaemonSet/node", "agent"),
    }


def test_a_cronjob_container_without_resources_is_reported() -> None:
    cronjob = _workload("CronJob", [_container("tick", probes=(), resources={})], name="nightly")

    result = _workload_problems([cronjob])

    assert "CronJob/nightly container tick: resource-missing — resources.requests.cpu not set" in (
        result.problems
    )


def test_every_container_of_a_workload_is_checked() -> None:
    deployment = _workload("Deployment", [_container("first"), _container("second", probes=())])

    result = _workload_problems([deployment])

    assert result.checked == {("Deployment/web", "first"), ("Deployment/web", "second")}
    assert result.problems == [
        "Deployment/web container second: readiness-probe-missing — no readinessProbe"
    ]


def test_a_native_sidecar_init_container_is_held_to_the_main_container_rules() -> None:
    sidecar = _container("proxy", probes=(), resources={}, restart_policy="Always")

    result = _workload_problems(
        [_workload("Deployment", [_container()], init_containers=[sidecar])]
    )

    assert ("Deployment/web", "proxy") in result.checked
    assert result.problems == [
        "Deployment/web container proxy: readiness-probe-missing — no readinessProbe",
        *(
            f"Deployment/web container proxy: resource-missing — resources.{field} not set"
            for field in REQUIRED_RESOURCES
        ),
    ]


def test_no_workload_in_the_render_fails_the_guard() -> None:
    result = _workload_problems([{"kind": "Service", "metadata": {"name": "web"}, "spec": {}}])

    assert result.checked == frozenset()
    assert result.problems == [NO_WORKLOAD]


# --- setup failures: the guard fails, never skips ---


def test_a_missing_helm_fails_the_guard(tmp_path: Path) -> None:
    with pytest.raises(ChartGuardSetupError, match="helm is not on PATH"):
        require_helm(search_path=str(tmp_path))


def test_a_missing_chart_lock_fails_the_guard(tmp_path: Path) -> None:
    chart = _tmp_chart(tmp_path)
    (chart / "Chart.lock").unlink()

    with pytest.raises(ChartGuardSetupError, match=BUILD_HINT_FRAGMENT):
        require_subchart_archives(chart)


def test_a_missing_subchart_archive_fails_the_guard(tmp_path: Path) -> None:
    chart = _tmp_chart(tmp_path)

    with pytest.raises(ChartGuardSetupError, match=BUILD_HINT_FRAGMENT) as raised:
        require_subchart_archives(chart)

    assert f"authentik-{_authentik_lock_version()}.tgz is missing" in str(raised.value)


def test_a_stale_subchart_archive_fails_the_guard(tmp_path: Path) -> None:
    chart = _tmp_chart(tmp_path)
    version = _authentik_lock_version()
    (chart / "charts").mkdir()
    packaged = yaml.safe_dump({"name": "authentik", "version": "0.0.1"}).encode()
    with tarfile.open(chart / "charts" / f"authentik-{version}.tgz", "w:gz") as tar:
        member = tarfile.TarInfo("authentik/Chart.yaml")
        member.size = len(packaged)
        tar.addfile(member, io.BytesIO(packaged))

    with pytest.raises(ChartGuardSetupError, match=BUILD_HINT_FRAGMENT) as raised:
        require_subchart_archives(chart)

    assert f"holds authentik 0.0.1, Chart.lock pins {version}" in str(raised.value)


def test_a_failing_render_fails_the_guard(tmp_path: Path) -> None:
    chart = tmp_path / "refusing"
    (chart / "templates").mkdir(parents=True)
    (chart / "Chart.yaml").write_text(
        "apiVersion: v2\nname: refusing\nversion: 0.1.0\n", encoding="utf-8"
    )
    (chart / "templates" / "refuse.yaml").write_text('{{ fail "render refused" }}\n', "utf-8")

    with pytest.raises(ChartGuardSetupError, match=r"helm template exited 1: .*render refused"):
        render(require_helm(), chart, BASE_VALUES)


def test_the_real_chart_archives_are_located() -> None:
    archives = require_subchart_archives(CHART_DIR)

    assert archives == {
        "authentik": CHART_DIR / "charts" / f"authentik-{_authentik_lock_version()}.tgz"
    }


def test_a_hardened_chart_owned_workload_passes() -> None:
    result = _security_problems([_owned([_hardened()], init_containers=[_hardened("init")])])

    assert result.problems == []
    assert result.checked == {("web", "app"), ("web", "init")}


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("allowPrivilegeEscalation", None),
        ("allowPrivilegeEscalation", True),
        ("capabilities", None),
        ("capabilities", {"drop": ["ALL"], "add": ["NET_ADMIN"]}),
        ("seccompProfile", {"type": "Unconfined"}),
        ("runAsNonRoot", None),
        ("readOnlyRootFilesystem", False),
    ],
)
def test_a_container_missing_a_baseline_field_is_reported(field: str, value: object) -> None:
    container = _hardened()
    if value is None:
        del container["securityContext"][field]
    else:
        container["securityContext"][field] = value

    result = _security_problems([_owned([container])])

    assert len(result.problems) == 1
    assert result.problems[0].startswith("Deployment/web container app: security-baseline")
    assert f"securityContext.{field}" in result.problems[0]


def test_an_init_container_of_a_chart_owned_workload_is_checked() -> None:
    init = _hardened("init", runAsNonRoot=None)

    result = _security_problems([_owned([_hardened()], init_containers=[init])])

    assert result.problems == [
        (
            "Deployment/web container init: security-baseline — securityContext.runAsNonRoot is "
            "None, must be True"
        )
    ]


@pytest.mark.parametrize("automount", [None, True])
def test_a_chart_owned_pod_that_mounts_the_token_is_reported(automount: object) -> None:
    result = _security_problems([_owned([_hardened()], automount=automount)])

    assert result.problems == [
        "Deployment/web: service-account-token-mounted — automountServiceAccountToken is not false"
    ]


def test_an_excepted_field_is_not_reported() -> None:
    container = _hardened(
        "falkordb-data-owner", runAsNonRoot=False, capabilities={"drop": ["ALL"], "add": ["CHOWN"]}
    )

    result = _security_problems([_owned([_hardened("falkordb"), container], component="falkordb")])

    assert result.problems == []


def test_an_exception_covers_only_its_own_fields() -> None:
    container = _hardened("falkordb-data-owner", runAsNonRoot=False, readOnlyRootFilesystem=False)

    result = _security_problems([_owned([container], component="falkordb")])

    assert [p.split(" — ")[1] for p in result.problems] == [
        "securityContext.readOnlyRootFilesystem is False, must be True"
    ]


def test_the_subchart_server_needs_no_read_only_root_or_token_setting() -> None:
    server = _hardened("server", readOnlyRootFilesystem=None)

    workload = _owned([server], component="server", chart="authentik-1", automount=None)

    result = _security_problems([workload])

    assert result.problems == []
    assert result.checked == {("server", "server")}


def test_the_subchart_server_is_held_to_the_other_fields() -> None:
    server = _hardened("server", runAsNonRoot=None)

    result = _security_problems([_owned([server], component="server", chart="authentik-1")])

    assert len(result.problems) == 1
    assert "securityContext.runAsNonRoot" in result.problems[0]


def test_another_subchart_workload_is_not_checked() -> None:
    result = _security_problems(
        [_owned([{"name": "x"}], component="redis", chart="other-1"), _owned([_hardened()])]
    )

    assert result.problems == []
    assert result.checked == {("web", "app")}


def test_an_exception_no_render_uses_is_reported() -> None:
    assert _exception_problems(set()) == [
        "exception falkordb/falkordb-data-owner: no render has this container"
    ]


def test_an_exception_without_a_reason_is_reported(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(
        SECURITY_EXCEPTIONS,  # pyright: ignore[reportArgumentType] - a dict at runtime
        ("web", "app"),
        {"runAsNonRoot": " ", "hostNetwork": "not a baseline field"},
    )

    problems = _exception_problems({("falkordb", "falkordb-data-owner"), ("web", "app")})

    assert problems == [
        "exception web/app: field runAsNonRoot has no reason",
        "exception web/app: hostNetwork is not a baseline field",
    ]


# --- the real chart ---


@pytest.mark.parametrize("profile", list(PROFILES))
def test_the_chart_renders_workloads_that_meet_the_rules(profile: str) -> None:
    result = _workload_problems(_rendered(profile))

    assert result.problems == [], "\n".join(f"{profile}: {p}" for p in result.problems)


def test_the_default_profile_checks_the_chart_workloads_and_its_job() -> None:
    checked = _workload_problems(_rendered("default")).checked

    assert {
        ("Deployment/ps-policy-system-ps-service", "ps-service"),
        ("Deployment/ps-policy-system-falkordb", "falkordb"),
        ("Deployment/ps-policy-system-ps-postgres", "ps-postgres"),
    } <= checked
    assert any(workload.startswith("Job/") for workload, _ in checked)


def test_the_authentik_profile_checks_the_subchart_server_and_worker() -> None:
    result = _workload_problems(_rendered("authentik"))

    assert ("Deployment/ps-authentik-server", "server") in result.checked
    assert ("Deployment/ps-authentik-worker", "worker") in result.checked
    assert result.problems == []


SECURITY_PROFILES = ("default", "authentik", "eval", "azure", "non-azure")


@pytest.mark.parametrize("profile", SECURITY_PROFILES)
def test_the_chart_renders_workloads_that_meet_the_hardening_baseline(profile: str) -> None:
    result = _security_problems(_rendered(profile))

    assert result.problems == [], "\n".join(f"{profile}: {p}" for p in result.problems)


def test_the_baseline_checks_every_chart_owned_container_and_the_authentik_server_and_worker() -> (
    None
):
    checked = (
        _security_problems(_rendered("eval")).checked
        | _security_problems(_rendered("authentik")).checked
    )

    assert {
        ("ps-service", "ps-service"),
        ("ps-service", "wait-for-postgres"),
        ("ps-service", "wait-for-falkordb"),
        ("ps-state-provision", "ps-state-provision"),
        ("falkordb", "falkordb"),
        ("falkordb", "falkordb-data-owner"),
        ("ps-postgres", "ps-postgres"),
        ("ps-postgres", "postgres-upgrade-dump"),
        ("ps-postgres", "postgres-upgrade-restore"),
        ("authentik-postgres", "authentik-postgres"),
        ("server", "server"),
        ("worker", "worker"),
    } <= checked


def test_every_security_exception_names_a_rendered_container_and_gives_a_reason() -> None:
    rendered: set[tuple[str, str]] = set()
    for profile in SECURITY_PROFILES:
        rendered |= _security_problems(_rendered(profile)).checked

    assert _exception_problems(rendered) == []

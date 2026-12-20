{{/*
Expand the name of the chart.
*/}}
{{- define "policy-system.name" -}}
{{- default .Chart.Name .Values.nameOverride | trunc 63 | trimSuffix "-" }}
{{- end }}

{{/*
Create a default fully qualified app name.
We truncate at 63 chars because some Kubernetes name fields are limited to
this (by the DNS naming spec).
*/}}
{{- define "policy-system.fullname" -}}
{{- if .Values.fullnameOverride }}
{{- .Values.fullnameOverride | trunc 63 | trimSuffix "-" }}
{{- else }}
{{- $name := default .Chart.Name .Values.nameOverride }}
{{- if contains $name .Release.Name }}
{{- .Release.Name | trunc 63 | trimSuffix "-" }}
{{- else }}
{{- printf "%s-%s" .Release.Name $name | trunc 63 | trimSuffix "-" }}
{{- end }}
{{- end }}
{{- end }}

{{/*
Common labels
*/}}
{{- define "policy-system.labels" -}}
helm.sh/chart: {{ printf "%s-%s" .Chart.Name .Chart.Version | replace "+" "_" | trunc 63 | trimSuffix "-" }}
{{ include "policy-system.selectorLabels" . }}
app.kubernetes.io/managed-by: {{ .Release.Service }}
{{- end }}

{{/*
Selector labels
*/}}
{{- define "policy-system.selectorLabels" -}}
app.kubernetes.io/name: {{ include "policy-system.name" . }}
app.kubernetes.io/instance: {{ .Release.Name }}
{{- end }}

{{/*
LiteLLM chat-model string for PS_LLMINTERFACE_MODEL: "<provider>/<name>".
name is .Values.llm.model when non-empty, else the provider's shipped default.
Any provider other than "azure" is treated as ollama, mirroring the env
branch ps-service-deployment.yaml had before issue #103.
*/}}
{{- define "policy-system.llmModel" -}}
{{- if eq .Values.llm.provider "azure" -}}
azure/{{ .Values.llm.model | default "gpt-5.4-mini" }}
{{- else -}}
ollama/{{ .Values.llm.model | default "phi3:mini" }}
{{- end -}}
{{- end }}

{{/*
LiteLLM embedding-model string for PS_LLMINTERFACE_EMBED_MODEL — same rule as
policy-system.llmModel, driven by .Values.llm.embedModel.
*/}}
{{- define "policy-system.llmEmbedModel" -}}
{{- if eq .Values.llm.provider "azure" -}}
azure/{{ .Values.llm.embedModel | default "text-embedding-3-large" }}
{{- else -}}
ollama/{{ .Values.llm.embedModel | default "nomic-embed-text" }}
{{- end -}}
{{- end }}

{{/*
Name of the durable (Premium SSD, Retain) StorageClass for FalkorDB's PVC
(AC-BI-014, issue #111). Computed once here so falkordb-storageclass.yaml and
falkordb-pvc.yaml never duplicate the literal name string.
*/}}
{{- define "policy-system.falkordbStorageClassName" -}}
{{- printf "%s-falkordb-durable" (include "policy-system.fullname" .) -}}
{{- end }}

{{/*
Name of the durable (Premium SSD, Retain) StorageClass for Authentik's
hand-rolled Postgres PVC (AC-BI-008, issue #129). Mirrors
policy-system.falkordbStorageClassName exactly, so
authentik-postgres-storageclass.yaml and authentik-postgres-pvc.yaml never
duplicate the literal name string.
*/}}
{{- define "policy-system.authentikPostgresStorageClassName" -}}
{{- printf "%s-authentik-postgres-durable" (include "policy-system.fullname" .) -}}
{{- end }}

{{/*
Name of the Secret consumed by the upstream `authentik` dependency's own
`authentik.existingSecret.secretName` value (AC-BI-010, issue #129 S3).
As of issue #159, this chart generates this Secret's own contents itself
(templates/authentik-credentials-secret.yaml, via
policy-system.generateOrReuseSecretValue) whenever
`authentik.credentialsExistingSecret` is unset -- the escape hatch, when set,
points this helper (and therefore the rendered Secret name) at an
operator-managed Secret instead. Mirrors
policy-system.psPostgresSigningSecretName's exact
"operator-managed-name-or-chart-generates" shape.

IMPORTANT: this helper's output cannot be embedded as live `{{ }}` template
syntax inside a values file -- Helm never templates values
files, and the upstream chart's own `authentik.secret.name` helper
(charts/authentik/templates/_helpers.tpl) substitutes
`authentik.existingSecret.secretName` verbatim with no `tpl` re-evaluation
(embedding template syntax there breaks `helm template` outright with a YAML
parse error, verified empirically -- see IMPL_SLICE_3.md). This helper exists
as the single documented definition of the pattern; the
`authentik.authentik.existingSecret.secretName` comment in values.yaml cites it and hardcode its *resolved* literal output for this repo's
one fixed Helm release name ("policy-system", scripts/deploy-ps-prod.sh's
HELM_RELEASE_NAME) -- kept in sync by hand with this helper's default output,
not by any automatic Helm wiring (see authentik-credentials-secret.yaml's own
fail() guard, issue #159, for the safety net when the two disagree).
*/}}
{{- define "policy-system.authentikCredentialsSecretName" -}}
{{- .Values.authentik.credentialsExistingSecret | default (printf "%s-authentik-credentials" (include "policy-system.fullname" .)) -}}
{{- end }}

{{/*
Name of the ConfigMap holding the Authentik Postgres connection settings (host, port,
user, name), rendered by templates/authentik-settings-configmap.yaml and read by the
upstream `authentik` dependency's server and worker Deployments through
`authentik.global.envFrom`. A fixed name, not derived from the release name, so the
literal in the values files (Helm never templates values files) always
matches it; the settings inside are derived from the release name and values.
*/}}
{{- define "policy-system.authentikSettingsConfigMapName" -}}
policy-system-authentik-settings
{{- end }}

{{/*
Name of the durable (Premium SSD, Retain) StorageClass for the single PS
Postgres server's PVC (AC-BI-006/AC-BI-008, issues #131/#130 Slice 5). Mirrors
policy-system.authentikPostgresStorageClassName exactly, so
ps-postgres-storageclass.yaml and ps-postgres-pvc.yaml never duplicate the
literal name string.
*/}}
{{- define "policy-system.psPostgresStorageClassName" -}}
{{- printf "%s-ps-postgres-durable" (include "policy-system.fullname" .) -}}
{{- end }}

{{/*
Names of the three PS Postgres credentials Secrets (issue #130 Slice 5):
admin (superuser; consumed only by the Postgres container), state role, signing
role. Each is "operator-managed name if psPostgres.<role>.existingSecret is
set, else the chart generates its own Secret" (ps-postgres-secret.yaml, issue
#159 lookup+randAlphaNum idiom) -- own Secret per role, never appended to
Authentik's or FalkorDB's (AC-BI-006's isolation extended to credentials).
*/}}
{{- define "policy-system.psPostgresAdminSecretName" -}}
{{- .Values.psPostgres.admin.existingSecret | default (printf "%s-ps-postgres-admin-credentials" (include "policy-system.fullname" .)) -}}
{{- end }}

{{- define "policy-system.psPostgresStateSecretName" -}}
{{- .Values.psPostgres.state.existingSecret | default (printf "%s-ps-postgres-state-credentials" (include "policy-system.fullname" .)) -}}
{{- end }}

{{- define "policy-system.psPostgresSigningSecretName" -}}
{{- .Values.psPostgres.signing.existingSecret | default (printf "%s-ps-postgres-signing-credentials" (include "policy-system.fullname" .)) -}}
{{- end }}

{{/*
Name of the Secret carrying PS_AUTHENTIK_API_TOKEN (issue #140) -- PS
Service's own service credential for calling Authentik's invitation-stage
API, consumed by ps-service-deployment.yaml's PS_AUTHENTIK_API_TOKEN env var.
Mirrors policy-system.psPostgresSigningSecretName's exact shape
("operator-managed name, or the chart renders one from a plain value") --
deliberately NOT policy-system.authentikCredentialsSecretName above, which is
a different Secret entirely (the upstream `authentik` dependency's own
consume-only credentials, provisioned externally by scripts/deploy-ps-prod.sh) --
this chart generates and owns this Secret's contents itself, same as
ps-postgres-secret.yaml does for Passkey Signing.
*/}}
{{- define "policy-system.authentikApiTokenSecretName" -}}
{{- .Values.psService.authentik.existingSecret | default (printf "%s-authentik-api-token" (include "policy-system.fullname" .)) -}}
{{- end }}

{{/*
Generates a Secret value once and makes it survive every subsequent `helm
upgrade` by reading it back from an already-installed Secret via `lookup`,
falling back to a freshly `randAlphaNum`-generated value when no live cluster
is reachable (`helm template`/`helm lint`/`helm unittest`, AC-BI-004) or the
named Secret/key does not exist yet (first install, AC-BI-001/AC-BI-002,
issue #159).

Re-implements the same lookup-then-generate idiom the bundled Authentik
dependency's own, unreferenced Bitnami common library implements at
charts/authentik-2026.8.5.tgz ->
authentik/charts/postgresql/charts/common/templates/_secrets.tpl's
common.secrets.passwords.manage (lines 103-110, 116-138) and
common.secrets.lookup (lines 164-175) -- NOT `include`-able from this chart's
own templates, because the postgresql sub-subchart it lives in is
dependency-condition-gated off in every profile this chart ships
(authentik.postgresql.enabled: false), and Helm excludes a
condition-disabled dependency's templates from the whole render's
named-template namespace entirely.

Usage:
{{ include "policy-system.generateOrReuseSecretValue" (dict "secretName" (include "some.secretName.helper" .) "key" "SOME_KEY" "length" 32 "context" $) }}

Params:
  - secretName - String - Required - name of the Secret to look up.
  - key        - String - Required - key inside that Secret's data to reuse if present.
  - length     - Int    - Required - length of a freshly generated value (randAlphaNum).
  - context    - Dict   - Required - the root context ($), for .Release.Namespace.
  - ignore     - List   - Optional - stored values to treat as absent (a retired placeholder that
                          must not survive an upgrade as the live credential, issue #165 F-1).
*/}}
{{- define "policy-system.generateOrReuseSecretValue" -}}
{{- $existing := lookup "v1" "Secret" .context.Release.Namespace .secretName -}}
{{- $stored := "" -}}
{{- if and $existing $existing.data (hasKey $existing.data .key) -}}
{{- $stored = index $existing.data .key | b64dec -}}
{{- end -}}
{{- if and $stored (not (has $stored (.ignore | default list))) -}}
{{- $stored -}}
{{- else -}}
{{- randAlphaNum (.length | int) -}}
{{- end -}}
{{- end -}}

{{/*
Host name of the public origin: psService.publicUrl without scheme, port or path.
*/}}
{{- define "policy-system.ingressHost" -}}
{{- if not .Values.psService.publicUrl }}
{{- fail "psService.publicUrl must be set when ingress.enabled=true: the Ingress host is derived from it (for example https://ps.example.com)." }}
{{- end }}
{{- $host := (urlParse .Values.psService.publicUrl).hostname }}
{{- if not $host }}
{{- fail "psService.publicUrl must be an absolute URL with a host when ingress.enabled=true (for example https://ps.example.com)." }}
{{- end }}
{{- $host }}
{{- end }}

{{/*
One Ingress path per entry of a paths file, each a Prefix rule to the named Service's http port.
Takes a dict with "root" (the chart context), "file" (a path below files/) and "service".
Blank lines and lines starting with "#" are skipped.
*/}}
{{- define "policy-system.ingressRules" -}}
{{- $ctx := . -}}
{{- range ($ctx.root.Files.Lines $ctx.file) }}
{{- $path := trim . }}
{{- if and $path (not (hasPrefix "#" $path)) }}
- path: {{ $path }}
  pathType: Prefix
  backend:
    service:
      name: {{ $ctx.service }}
      port:
        name: http
{{- end }}
{{- end }}
{{- end }}

{{/*
Host name of the public origin for the Gateway API routes, and the failure when the Gateway name is missing.
*/}}
{{- define "policy-system.gatewayHost" -}}
{{- if not .Values.gatewayApi.parentRef.name }}
{{- fail "gatewayApi.parentRef.name must be set when gatewayApi.enabled=true: it is the Gateway the routes attach to." }}
{{- end }}
{{- if not .Values.psService.publicUrl }}
{{- fail "psService.publicUrl must be set when gatewayApi.enabled=true: the route host is derived from it (for example https://ps.example.com)." }}
{{- end }}
{{- $host := (urlParse .Values.psService.publicUrl).hostname }}
{{- if not $host }}
{{- fail "psService.publicUrl must be an absolute URL with a host when gatewayApi.enabled=true (for example https://ps.example.com)." }}
{{- end }}
{{- $host }}
{{- end }}

{{/*
HTTPRoute parentRefs of the Gateway named in gatewayApi.parentRef.
*/}}
{{- define "policy-system.gatewayParentRefs" -}}
- group: gateway.networking.k8s.io
  kind: Gateway
  name: {{ .Values.gatewayApi.parentRef.name }}
  {{- with .Values.gatewayApi.parentRef.namespace }}
  namespace: {{ . }}
  {{- end }}
  {{- with .Values.gatewayApi.parentRef.listener }}
  sectionName: {{ . }}
  {{- end }}
{{- end }}

{{/*
One HTTPRoute rule per entry of a paths file, each a PathPrefix match to the named Service's port 80 named http.
Takes a dict with "root" (the chart context), "file" (a path below files/) and "service".
Blank lines and lines starting with "#" are skipped.
*/}}
{{- define "policy-system.httpRouteRules" -}}
{{- $ctx := . -}}
{{- range ($ctx.root.Files.Lines $ctx.file) }}
{{- $path := trim . }}
{{- if and $path (not (hasPrefix "#" $path)) }}
- matches:
    - path:
        type: PathPrefix
        value: {{ $path }}
  backendRefs:
    - name: {{ $ctx.service }}
      port: {{ $ctx.port }}
{{- end }}
{{- end }}
{{- end }}

{{/*
psService.maxRequestBodyBytes as integer text; fails the render for a value that is not positive.
Helm numbers are float64, so int64 keeps large values from printing in exponent form.
*/}}
{{- define "policy-system.maxRequestBodyBytes" -}}
{{- $bytes := int64 .Values.psService.maxRequestBodyBytes -}}
{{- if lt $bytes 1 }}
{{- fail "psService.maxRequestBodyBytes must be a positive number of bytes." }}
{{- end }}
{{- $bytes }}
{{- end }}

{{/*
NGINX request body limit of the PS Service Ingress as integer text: 1.5 times
psService.maxRequestBodyBytes, rounded up, so the Ingress never rejects a body the application accepts.
*/}}
{{- define "policy-system.ingressBodySizeBytes" -}}
{{- div (add (mul (int64 (include "policy-system.maxRequestBodyBytes" .)) 3) 1) 2 -}}
{{- end }}

{{/*
A chart value as whole-number text, checked at render time.
Input: a dict with "value" (the raw chart value), "key" (its dotted values path, used in
messages) and "minimum" (the smallest allowed whole number).
Output: the value as integer text with no exponent form (Helm reads numbers as float64, so a
large value would otherwise print as 1e+07).
Fails the render with "<key> must be a whole number, got <v>." when the value is not a number
(a string, including a quoted number, a boolean or null) or has a fractional part, and with
"<key> must be at least <minimum>, got <v>." when it is below the minimum.
*/}}
{{- define "policy-system.wholeNumberAtLeast" -}}
{{- $value := .value -}}
{{- if not (or (kindIs "float64" $value) (kindIs "int64" $value) (kindIs "int" $value)) }}
{{- fail (printf "%s must be a whole number, got %v." .key $value) }}
{{- end }}
{{- if ne (float64 $value) (float64 (int64 $value)) }}
{{- fail (printf "%s must be a whole number, got %v." .key $value) }}
{{- end }}
{{- if lt (int64 $value) (int64 .minimum) }}
{{- fail (printf "%s must be at least %d, got %d." .key (int64 .minimum) (int64 $value)) }}
{{- end }}
{{- int64 $value -}}
{{- end }}

{{/*
Seconds Kubernetes gives the PS Service pod between SIGTERM and SIGKILL.
Input: the root context; reads .Values.psService.gracefulShutdownSeconds (validated by
policy-system.wholeNumberAtLeast, so a bad value fails the render with its own message).
Output: the graceful-shutdown window, plus the time PS Service spends stopping the graph gateway
(the PS_SERVICE_SHUTDOWN_STOP_BUDGET_SECONDS default; the chart does not set that variable), plus
a margin for process exit.
*/}}
{{- define "policy-system.psServiceTerminationGracePeriodSeconds" -}}
{{- $window := include "policy-system.wholeNumberAtLeast" (dict "value" .Values.psService.gracefulShutdownSeconds "key" "psService.gracefulShutdownSeconds" "minimum" 0) | int64 -}}
{{- $stopBudgetSeconds := 15 -}}
{{- $exitMarginSeconds := 5 -}}
{{- add $window $stopBudgetSeconds $exitMarginSeconds -}}
{{- end }}

{{/*
Whether the release uses the production profile, as "true" or "" (empty means false).
Input: the root context; reads .Values.isProductionProfile: true in values.yaml, false in values-eval.yaml.
Fails the render with "isProductionProfile must be true or false, got <v>." when the value is
not a boolean.
*/}}
{{- define "policy-system.isProductionProfile" -}}
{{- $isProduction := .Values.isProductionProfile -}}
{{- if not (kindIs "bool" $isProduction) }}
{{- fail (printf "isProductionProfile must be true or false, got %v." $isProduction) }}
{{- end }}
{{- ternary "true" "" $isProduction -}}
{{- end }}

{{/*
psService.curatedSource.allowInsecureHttp as "true" or "false".
Input: the root context; reads .Values.psService.curatedSource.allowInsecureHttp and, through
policy-system.isProductionProfile, .Values.isProductionProfile.
Fails the render with "psService.curatedSource.allowInsecureHttp must be true or false." when
the value is not a boolean, and with "psService.curatedSource.allowInsecureHttp=true is refused
when isProductionProfile=true: ..." when both are true.
*/}}
{{- define "policy-system.curatedSourceAllowInsecureHttp" -}}
{{- $allow := .Values.psService.curatedSource.allowInsecureHttp -}}
{{- if not (kindIs "bool" $allow) }}
{{- fail "psService.curatedSource.allowInsecureHttp must be true or false." }}
{{- end }}
{{- $isProduction := include "policy-system.isProductionProfile" . -}}
{{- if and $allow $isProduction }}
{{- fail "psService.curatedSource.allowInsecureHttp=true is refused when isProductionProfile=true: the production profile fetches the curated source over https only." }}
{{- end }}
{{- ternary "true" "false" $allow -}}
{{- end }}

{{/*
Init containers that upgrade the data directory of a Postgres Deployment to the major version of
its image (issue #453, files/postgres-major-upgrade.sh). Takes a dict with `postgres` (the values
block that has `image`, `majorUpgrade` and `resources`), `user` (the superuser) and `volume` (the
name of the data volume). Renders nothing when the upgrade is off, or when the server image has
the same major version as the old image, as when an operator stays on Postgres 16.
*/}}
{{- define "policy-system.postgresMajorUpgradeInitContainers" -}}
{{- $postgres := .postgres -}}
{{- $from := $postgres.majorUpgrade.fromImage -}}
{{- $fromMajor := regexFind "^[0-9]+" (toString $from.tag) -}}
{{- $toMajor := regexFind "^[0-9]+" (toString $postgres.image.tag) -}}
{{- if and $postgres.majorUpgrade.enabled (or (not $toMajor) (ne $fromMajor $toMajor)) }}
{{- range $phase := list "dump" "restore" }}
{{- $image := ternary $from $postgres.image (eq $phase "dump") }}
- name: postgres-upgrade-{{ $phase }}
  image: "{{ $image.repository }}:{{ $image.tag }}"
  command: ["sh", "/postgres-major-upgrade/postgres-major-upgrade.sh", {{ $phase | quote }}]
  env:
    - name: PGDATA
      value: /var/lib/postgresql/data/pgdata
    - name: POSTGRES_USER
      value: {{ $.user | quote }}
  {{- with $postgres.resources }}
  resources:
    {{- toYaml . | nindent 4 }}
  {{- end }}
  securityContext:
    {{- include "policy-system.containerSecurityContext" (dict "uid" 70) | nindent 4 }}
  volumeMounts:
    - name: {{ $.volume }}
      mountPath: /var/lib/postgresql/data
    - name: postgres-major-upgrade
      mountPath: /postgres-major-upgrade
      readOnly: true
    # The script's temporary socket directory (mktemp -d) on the read-only root filesystem.
    - name: tmp
      mountPath: /tmp
{{- end }}
{{- end }}
{{- end }}

{{/*
Name of the Secret holding AZURE_API_KEY: the operator-managed llm.existingSecret, else the
chart's own. Read by ps-service-deployment.yaml and targeted by external-secrets.yaml.
*/}}
{{- define "policy-system.llmSecretName" -}}
{{- .Values.llm.existingSecret | default (printf "%s-llm-credentials" (include "policy-system.fullname" .)) -}}
{{- end }}

{{/*
Hardening baseline of every container and init container the chart owns (issue #292): no
privilege escalation, no Linux capabilities, the runtime's default seccomp profile, a non-root
user and a read-only root filesystem. Takes a dict with `uid`, the image's own unprivileged user,
also used as the group: 10001 for PS Service (Dockerfile), 70 for the Postgres alpine images, 999
for FalkorDB. Writable paths are emptyDir or data volumes. The containers that differ are listed,
with their reasons, in ps-service/tests/guardrails/test_chart_workloads.py.
*/}}
{{- define "policy-system.containerSecurityContext" -}}
allowPrivilegeEscalation: false
capabilities:
  drop: ["ALL"]
readOnlyRootFilesystem: true
runAsNonRoot: true
runAsUser: {{ .uid }}
runAsGroup: {{ .uid }}
seccompProfile:
  type: RuntimeDefault
{{- end }}

{{/*
Pod-level part of the baseline: the default seccomp profile and, when the dict has `fsGroup`, the
group that owns the pod's volumes. OnRootMismatch changes ownership only when the volume's root does
not match, so a large data volume is not walked on every start.
*/}}
{{- define "policy-system.podSecurityContext" -}}
seccompProfile:
  type: RuntimeDefault
{{- with .fsGroup }}
fsGroup: {{ . }}
fsGroupChangePolicy: OnRootMismatch
{{- end }}
{{- end }}

{{/*
The one exception to the baseline: the init container that hands FalkorDB's data volume to its
server user (uid 999) before the server starts. Data written by an older, root-run image, or kept
in `redis-data-*.rdb` by the Valkey move (issue #454), is owned by root, and the image's own
entrypoint would then keep the server running as root. It runs as root with only CHOWN, and
DAC_READ_SEARCH to walk directories the server made private (umask 0077).
*/}}
{{- define "policy-system.falkordbDataOwnerSecurityContext" -}}
allowPrivilegeEscalation: false
capabilities:
  drop: ["ALL"]
  add: ["CHOWN", "DAC_READ_SEARCH"]
readOnlyRootFilesystem: true
runAsNonRoot: false
runAsUser: 0
runAsGroup: 0
seccompProfile:
  type: RuntimeDefault
{{- end }}

{{/*
PS_SERVICE_FORWARDED_ALLOW_IPS from psService.forwardedAllowIps.
Input: the root context. Output: the entries joined with commas. Fails the render unless the value
is a non-empty list of non-empty strings; PS Service checks that each entry is an IP address, a
CIDR network or a lone "*".
*/}}
{{- define "policy-system.forwardedAllowIps" -}}
{{- $entries := .Values.psService.forwardedAllowIps -}}
{{- if or (not (kindIs "slice" $entries)) (empty $entries) }}
{{- fail "psService.forwardedAllowIps must be a non-empty list of IP addresses and CIDR networks, or [\"*\"]." }}
{{- end }}
{{- range $entries }}
{{- if or (not (kindIs "string" .)) (empty .) }}
{{- fail (printf "psService.forwardedAllowIps entries must be non-empty strings, got %v." .) }}
{{- end }}
{{- end }}
{{- join "," $entries -}}
{{- end }}

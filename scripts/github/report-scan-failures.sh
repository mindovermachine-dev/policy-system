#!/usr/bin/env bash
# Reports the failed scans of the weekly scheduled-scans.yml as triage issues.
#
# Usage: RUN_URL=<address of the run> report-scan-failures.sh <scan>=<result>...
#
# Each argument names a scan job and its result (success, failure, cancelled or skipped). For each
# failed scan, the open issue titled "Weekly scan failed: <scan>" gets a comment that links the
# run; when there is none, a new issue with that title and the `needs-triage` label is opened. The
# lookup goes by title, not by label, so an issue that was triaged but is still open keeps
# collecting the failures of its scan. Needs `gh` with a token that may write issues.
#
# Exit codes: 0 done, 2 a malformed argument (nothing was called), other: a failed `gh` call.
set -euo pipefail

: "${RUN_URL:?RUN_URL must name the workflow run}"

for pair in "$@"; do
  scan="${pair%%=*}"
  if [[ "$pair" != *=* || ! "$scan" =~ ^[a-z0-9-]+$ ]]; then
    echo "report-scan-failures: malformed argument '$pair', expected <scan>=<result>" >&2
    exit 2
  fi
done

for pair in "$@"; do
  scan="${pair%%=*}"
  result="${pair#*=}"
  [ "$result" = failure ] || continue

  title="Weekly scan failed: $scan"
  number="$(gh issue list --state open --limit 100 --search "in:title \"$title\"" \
    --json number,title --jq ".[] | select(.title == \"$title\") | .number" | head -n 1)"

  if [ -n "$number" ]; then
    gh issue comment "$number" --body "The weekly \`$scan\` scan failed again: $RUN_URL"
    echo "report-scan-failures: $scan failed, commented on #$number"
  else
    gh issue create --title "$title" --label needs-triage --body "$(cat <<EOF
The weekly \`$scan\` scan of \`main\` failed: $RUN_URL

The job log of the run names what was found. See "Weekly scans" on the checks page
(https://docs.mindovermachine.dev/policy-system/development/checks/#weekly-scans) for what the
scan checks and how to fix a finding. Later failures of this scan are added here as comments
while this issue is open.
EOF
)"
    echo "report-scan-failures: $scan failed, opened an issue"
  fi
done

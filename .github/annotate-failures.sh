#!/usr/bin/env bash
# Names what failed in an annotation of the job: the engine reads it (`failed_checks`) and tells the task's worker, who does not see
# the log of CI. The arguments are logs, or folders of logs: their FAILED and ERROR lines, else the end of each log. One
# annotation, since GitHub keeps ten of a step.
set -uo pipefail
lines=$(grep -rhE '^(FAILED|ERROR) ' "$@" | sort -u | cut -c 1-400 | head -n 30)
[ -n "$lines" ] || lines=$(find "$@" -type f -name '*.log' -exec tail -n 20 {} \; | cut -c 1-400 | tail -n 60)
[ -n "$lines" ] || exit 0
lines=${lines//'%'/'%25'}
lines=${lines//$'\r'/}
echo "::error title=What failed::${lines//$'\n'/'%0A'}"

#!/usr/bin/env bash
set -euo pipefail

base_url="${1:-http://localhost:8080}"

check_json() {
  local path="$1"
  local expected="$2"
  local body

  body="$(curl --fail --silent --show-error "${base_url}${path}")"
  printf '%-18s %s\n' "${path}" "${body}"
  if [[ "${body}" != *"${expected}"* ]]; then
    printf 'Expected %s response to contain: %s\n' "${path}" "${expected}" >&2
    exit 1
  fi
}

check_json "/healthz" '"status":"ok"'
check_json "/readyz" '"status":"ready"'
check_json "/api/info" '"app":"kuberehearse-demo"'
check_json "/api/prometheus/status" '"available":true'

metrics="$(curl --fail --silent --show-error "${base_url}/metrics")"
grep -q '^kuberehearse_http_requests_total ' <<<"${metrics}"
grep -q '^kuberehearse_app_info{' <<<"${metrics}"
printf '%-18s %s\n' "/metrics" "Prometheus metrics present"

legacy_headers="$(curl --fail --silent --show-error --dump-header - --output /dev/null "${base_url}/legacy-metrics")"
if grep -qi '^content-type:' <<<"${legacy_headers}"; then
  printf '/legacy-metrics unexpectedly returned a Content-Type header\n' >&2
  exit 1
fi
printf '%-18s %s\n' "/legacy-metrics" "Content-Type intentionally absent"

printf 'All endpoint checks passed.\n'

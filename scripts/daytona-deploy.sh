#!/usr/bin/env bash
set -euo pipefail

if ! docker info >/dev/null 2>&1; then
  nohup dockerd --host=unix:///var/run/docker.sock \
    > /tmp/kuberehearse-dockerd.log 2>&1 &

  for attempt in $(seq 1 30); do
    if docker info >/dev/null 2>&1; then
      break
    fi
    if [[ "${attempt}" -eq 30 ]]; then
      printf 'Docker daemon did not become ready. Recent log output:\n' >&2
      tail -50 /tmp/kuberehearse-dockerd.log >&2
      exit 1
    fi
    sleep 1
  done
fi

exec ./scripts/local-deploy.sh

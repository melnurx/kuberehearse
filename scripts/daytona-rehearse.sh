#!/usr/bin/env bash
set -euo pipefail

repo_dir="${KUBEREHEARSE_DIR:-/workspace/kuberehearse}"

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

if [[ "$#" -eq 0 ]]; then
  set -- run scenarios/app-upgrade.yaml
fi

mkdir -p /root/.kube

docker run --rm --network host \
  --volume /var/run/docker.sock:/var/run/docker.sock \
  --volume "${repo_dir}:${repo_dir}" \
  --volume /root/.kube:/root/.kube \
  --volume /usr/local/bin/docker:/usr/local/bin/docker:ro \
  --volume /usr/local/bin/k3d:/usr/local/bin/k3d:ro \
  --volume /usr/local/bin/kubectl:/usr/local/bin/kubectl:ro \
  --volume /usr/local/bin/helm:/usr/local/bin/helm:ro \
  --workdir "${repo_dir}" \
  python:3.12-slim \
  sh -lc \
  'python -m pip install --quiet --disable-pip-version-check --root-user-action=ignore -r requirements-orchestrator.txt && exec python -m kuberehearse "$@"' \
  sh "$@"

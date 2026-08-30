#!/usr/bin/env bash
set -euo pipefail

cluster_name="${CLUSTER_NAME:-kuberehearse}"
namespace="${NAMESPACE:-kuberehearse}"
release="${RELEASE:-kuberehearse-demo}"
image_repository="${IMAGE_REPOSITORY:-kuberehearse-demo}"
image_tag="${IMAGE_TAG:-0.1.0}"
app_version="${APP_VERSION:-${image_tag}}"

for command_name in docker k3d kubectl helm; do
  if ! command -v "${command_name}" >/dev/null 2>&1; then
    printf 'Required command not found: %s\n' "${command_name}" >&2
    exit 1
  fi
done

if ! docker info >/dev/null 2>&1; then
  printf 'Docker is installed but its daemon is unavailable. Start Docker/Colima and retry.\n' >&2
  exit 1
fi

if ! k3d cluster get "${cluster_name}" >/dev/null 2>&1; then
  k3d cluster create "${cluster_name}"
fi

docker build --tag "${image_repository}:${image_tag}" .
k3d image import "${image_repository}:${image_tag}" --cluster "${cluster_name}"

helm upgrade --install "${release}" ./charts/kuberehearse-demo \
  --namespace "${namespace}" \
  --create-namespace \
  --set "image.repository=${image_repository}" \
  --set-string "image.tag=${image_tag}" \
  --set-string "app.version=${app_version}"

kubectl rollout status "deployment/${release}" --namespace "${namespace}" --timeout=120s
kubectl rollout status "deployment/${release}-prometheus" --namespace "${namespace}" --timeout=120s

printf '\nKubeRehearse demo is ready. Next run:\n'
printf '  kubectl port-forward service/%s 8080:80 -n %s\n' "${release}" "${namespace}"
printf 'Then open http://localhost:8080 or run: make test\n'

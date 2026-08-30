# KubeRehearse Demo

KubeRehearse is a deterministic Kubernetes upgrade-rehearsal demo for the Daytona HackSprint London 2026. It deploys a small FastAPI service and Prometheus, upgrades components in k3d, probes both the workload and monitoring plane, and retains command-level evidence for every verdict.

## Prerequisites

- Python 3.12 for running without containers
- Docker (Docker Desktop or Colima on macOS)
- k3d
- kubectl
- Helm 3
- curl

On macOS with Homebrew, the missing command-line tools can be installed with:

```bash
brew install colima docker k3d kubectl helm
colima start
```

## Run locally without Kubernetes

```bash
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
uvicorn app.main:app --host 0.0.0.0 --port 8080
```

Open <http://localhost:8080>. `APP_VERSION` defaults to `0.1.0`; override it with `APP_VERSION=0.2.0 uvicorn ...`.

The landing page links directly to health, readiness, application info, standards-compliant metrics, the intentionally incompatible legacy fixture, Prometheus status, and FastAPI documentation.

## Run with Docker

```bash
docker build -t kuberehearse-demo:0.1.0 .
docker run --rm -p 8080:8080 -e APP_VERSION=0.1.0 kuberehearse-demo:0.1.0
```

## Deploy to local k3d/k3s

Run these commands from the repository root:

```bash
k3d cluster create kuberehearse

docker build -t kuberehearse-demo:0.1.0 .

k3d image import kuberehearse-demo:0.1.0 \
  --cluster kuberehearse

helm upgrade --install kuberehearse-demo \
  ./charts/kuberehearse-demo \
  --namespace kuberehearse \
  --create-namespace \
  --set image.repository=kuberehearse-demo \
  --set-string image.tag=0.1.0 \
  --set-string app.version=0.1.0

kubectl get pods -n kuberehearse
kubectl rollout status deployment/kuberehearse-demo -n kuberehearse
```

For the same workflow in one command:

```bash
./scripts/local-deploy.sh
```

The script creates the cluster only when it does not already exist, then builds, imports, deploys, and waits for readiness. The corresponding individual Make targets are `make cluster`, `make build`, `make import`, and `make deploy`.

## Port-forward and verify

Keep this running in one terminal:

```bash
kubectl port-forward \
  service/kuberehearse-demo \
  8080:80 \
  -n kuberehearse
```

To open the Prometheus UI in another terminal:

```bash
kubectl port-forward service/kuberehearse-demo-prometheus 9090:9090 -n kuberehearse
```

Open <http://localhost:9090/targets> or query `up{job="kuberehearse-demo"}` at <http://localhost:9090/query>.

In another terminal:

```bash
curl http://localhost:8080/healthz
curl http://localhost:8080/readyz
curl http://localhost:8080/api/info
curl http://localhost:8080/metrics
curl -v http://localhost:8080/legacy-metrics
```

Or use `make port-forward` in the first terminal and `make test` in the second. The fastest health check is:

```bash
curl --fail http://localhost:8080/healthz
```

## Prometheus compatibility fixture

`/metrics` is the normal endpoint. It uses `prometheus-client`, returns the Prometheus content type (`text/plain; version=0.0.4; charset=utf-8`), and includes the custom request counter and application info alongside the default Python/process metrics.

`/legacy-metrics` returns the same valid text-format body but intentionally sends **no `Content-Type` header at all**. Starlette still supplies ordinary HTTP metadata such as `Content-Length`; the missing content type reproduces a legacy-exporter behaviour for a later Prometheus 2-to-3 compatibility rehearsal. This is a fixture, not a bug, and it is never used by the Kubernetes probes.

The Helm chart includes a single-node Prometheus Deployment and a five-second static scrape. The ordinary chart defaults to Prometheus 3.14.0 and `/metrics`. Rehearsal scenarios override the image tag and scrape path per phase.

## Rehearse the Prometheus 2-to-3 breaking change

The regression scenario pins Prometheus 2.55.1 and scrapes `/legacy-metrics`, then upgrades to 3.14.0 without changing that target. Prometheus 2 treats a missing content type as the text protocol; Prometheus 3 rejects it. The expected demo outcome is a failed upgrade check with `up=0`:

```bash
make rehearse-prometheus
```

The remediation scenario performs the same upgrade while scraping the compliant `/metrics` endpoint. It should pass with `up=1` before and after:

```bash
make rehearse-prometheus-fixed
```

Run the same pair on Linux/AMD64 in Daytona:

```bash
make daytona-prometheus
make daytona-prometheus-fixed
```

The first command intentionally exits non-zero after downloading its FAIL evidence. That failure is the product result, not a broken test harness.

## Upgrade from 0.1.0 to 0.2.0

The application version is runtime configuration, so the same source can be built with a new image tag and cleanly upgraded:

```bash
docker build -t kuberehearse-demo:0.2.0 .
k3d image import kuberehearse-demo:0.2.0 --cluster kuberehearse

helm upgrade kuberehearse-demo \
  ./charts/kuberehearse-demo \
  --namespace kuberehearse \
  --set image.repository=kuberehearse-demo \
  --set-string image.tag=0.2.0 \
  --set-string app.version=0.2.0

kubectl rollout status deployment/kuberehearse-demo -n kuberehearse
curl http://localhost:8080/api/info
```

`kubectl port-forward` attaches to one backing pod, so it may exit when that pod is replaced during the rolling upgrade. If the final `curl` cannot connect, start the port-forward command again and retry it.

With Make, use `make build import deploy IMAGE_TAG=0.2.0`.

## Remove local resources

Uninstall only the Helm release:

```bash
helm uninstall kuberehearse-demo --namespace kuberehearse
# or: make undeploy
```

Delete the entire local cluster:

```bash
k3d cluster delete kuberehearse
# or: make clean
```

## Daytona sandbox deployment

`Dockerfile.daytona` defines a Linux Docker-in-Docker sandbox with k3d, kubectl, Helm 3, and this repository preloaded. Daytona builds the sandbox snapshot remotely, so an Apple Silicon development machine does not leak an ARM-only application image into the AMD64 sandbox.

Create and deploy the sandbox:

```bash
daytona create \
  --name kuberehearse \
  --target eu \
  --cpu 2 \
  --memory 4 \
  --disk 10 \
  --auto-stop 60 \
  --dockerfile Dockerfile.daytona \
  --context .

daytona exec kuberehearse -- \
  bash -lc 'cd /workspace/kuberehearse && ./scripts/daytona-deploy.sh'
```

The Daytona helper starts the snapshot's Docker daemon when necessary, then delegates to the same local k3d deployment workflow used on macOS.

Run the service port-forward inside the sandbox, then request a signed preview URL for port 8080:

```bash
daytona exec kuberehearse -- \
  bash -lc 'nohup kubectl port-forward --address 0.0.0.0 service/kuberehearse-demo 8080:80 --namespace kuberehearse > /tmp/kuberehearse-port-forward.log 2>&1 &'

daytona preview-url kuberehearse --port 8080
```

The Daytona HTTPS preview proxy supplies a generic `text/plain` content type when an upstream response omits it. That proxy normalization does not affect the intended Prometheus compatibility rehearsal: Prometheus will scrape `/legacy-metrics` directly through the in-cluster Service, where the application still omits the header.

The Daytona MCP server is optional. The CLI commands above provide all sandbox lifecycle and execution operations needed by this demo.

## Run the first upgrade rehearsal

Install the orchestration-only dependency into the local virtual environment:

```bash
.venv/bin/python -m pip install -r requirements-orchestrator.txt
```

Then run the deterministic application upgrade scenario:

```bash
.venv/bin/python -m kuberehearse run scenarios/app-upgrade.yaml
# or: make rehearse-app
```

The scenario builds and deploys `0.1.0`, checks the application, upgrades to `0.2.0`, and repeats the same checks. Every command, HTTP assertion, and final verdict is written beneath `.rehearsals/app-upgrade-*/` as `report.json`, `report.md`, command logs, and port-forward logs.

Inside the Daytona sandbox, run the same scenario in its pinned Python utility container:

```bash
daytona exec kuberehearse -- \
  bash -lc 'cd /workspace/kuberehearse && ./scripts/daytona-rehearse.sh'
```

The utility container shares the sandbox Docker socket, Kubernetes configuration, and static CLI tools. This keeps the Docker-in-Docker snapshot small while ensuring the orchestration code runs with Python 3.12 on `linux/amd64`.

### What the scenario YAML controls

`scenarios/app-upgrade.yaml` is the declarative input to the runner. Its sections map directly to the rehearsal:

- `cluster`: the k3d cluster to create or reuse.
- `build`: Docker context, Dockerfile, and image repository.
- `helm`: chart, release, namespace, Deployment, and Service names.
- `baseline`: the image tag, `APP_VERSION`, and optional `helmValues` installed first.
- `upgrade`: the image tag, `APP_VERSION`, and optional `helmValues` installed second.
- `checks`: assertions run identically before and after the upgrade. Checks can target another Service/port, use dotted JSON paths, and retry with `eventuallySeconds`. `$version` resolves to the current phase's `appVersion`.

Run that YAML locally:

```bash
.venv/bin/python -m kuberehearse run scenarios/app-upgrade.yaml
```

Or let the host-side adapter create/reuse Daytona, synchronize the source, run the same YAML remotely, and download its evidence:

```bash
.venv/bin/python -m kuberehearse daytona scenarios/app-upgrade.yaml
# or: make daytona-run
```

Downloaded Daytona evidence is stored under `.rehearsals/daytona/`. The sandbox is preserved by default. Add `--stop` to stop it after evidence retrieval or `--delete` to remove it permanently.

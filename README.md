# KubeRehearse Demo

KubeRehearse is a deterministic Kubernetes upgrade-rehearsal demo for the Daytona HackSprint London 2026. It deploys a small FastAPI service and Prometheus, upgrades components in k3d, probes both the workload and monitoring plane, and retains command-level evidence for every verdict.

> **Your pipeline proves the upgrade installs. KubeRehearse proves the system still behaves.**

KubeRehearse does not predict the future from configuration. It executes candidate futures safely in separate Daytona sandboxes, verifies each with deterministic checks, and presents the comparison in a live control room.

## Judge demo: real dependency PR, two Daytona futures

Install the small host-side orchestration dependency set, then launch the demo from the repository root:

```bash
.venv/bin/python -m pip install -r requirements-orchestrator.txt
make demo-daytona
```

This opens <http://127.0.0.1:8765> **before provisioning anything**. The opening screen discovers a real, open Renovate PR in `melnurx/kuberehearse` through GitHub's public read-only API. It enables **Rehearse in Kubernetes** only when fresh GitHub evidence proves all of the following:

- the author is the Renovate bot;
- the only changed file is `demo/renovate-prometheus/Chart.yaml`;
- that Helm v3 file changes the `prometheus` dependency from exactly `25.30.0` to `26.0.0`;
- the dependency still points at the Prometheus community chart repository; and
- the selected head SHA has not changed when the button is clicked.

No GitHub token, OAuth flow, write permission, webhook, or KubeRehearse GitHub App is required. A public-API failure is shown explicitly. The process may retain the last metadata it genuinely fetched, but a fleet cannot start without fresh validation; it never fabricates a PR. If the host has already exhausted GitHub's anonymous public quota, an optional `GITHUB_TOKEN` or `GH_TOKEN` raises the rate limit without adding any write operation or UI authentication flow.

The PR is the real upstream Helm dependency boundary. The current hackathon engine deliberately remains a lightweight deterministic fixture: it executes the exact Prometheus runtime compatibility boundary introduced by that chart transition, **2.55.1 → 3.0.0**, without claiming to install the upstream chart.

After the judge clicks the validated PR, KubeRehearse concurrently creates or reuses exactly two independent Linux/AMD64 Daytona sandboxes:

The demo defaults to 3 GiB per sandbox. Stop unrelated sandboxes first if the account is already at its active-resource limit.

| Universe | Sandbox | Baseline | Candidate future | Expected |
|---|---|---|---|---|
| Baseline | `kuberehearse-control` | Prometheus 2.55.1 + `/legacy-metrics` | Known-good state retained | PASS |
| Upgrade as-is | `kuberehearse-proposed` | Prometheus 2.55.1 + `/legacy-metrics` | Prometheus 3.0.0 + unchanged legacy scrape | Expected regression |

When the regression is proven, the Control Room offers **Verify known remediation** as an optional, separate third question. It launches only `kuberehearse-remediated`, verifies the known protocol fallback in an isolated future, and retains its own evidence. The primary merge decision never waits for this run.

The cards are driven by real Daytona lifecycle events and runner stages. Final verdicts come only from each downloaded `report.json`; the dashboard does not infer or hardcode them from the PR. The selected PR number, base SHA, head SHA, branch, and dependency versions are attached to fleet state and retained with per-universe evidence under `.rehearsals/fleet/<run-id>/`.

The intended failure is the product result: the Proposed Prometheus Deployment rolls out, its pod and server remain ready, but `up{job="kuberehearse-demo"}` becomes `0`. In other words, deployment success is not behavioural compatibility.

Useful demo variants:

```bash
# Open the control room and wait for a click before provisioning
.venv/bin/python -m kuberehearse demo --manual-start

# Keep the browser closed (useful for automation)
.venv/bin/python -m kuberehearse demo --no-open

# Preserve the original all-at-once three-universe capability
make demo-daytona-full

# Stop the active sandboxes after retrieving evidence
.venv/bin/python -m kuberehearse demo --stop
```

`make demo-daytona` is the submission path: two concurrent universes followed by an optional remediation run. `make demo-daytona-full` is the preserved fallback: baseline, upgrade as-is, and candidate remediation all run concurrently as before.

Daytona is structurally important here: each universe gets its own disposable sandbox, Docker daemon, k3d cluster, Kubernetes state, and evidence. The host Mac never exports its Apple Silicon image into these Ubuntu/AMD64 environments; every workload image is built inside its destination sandbox.

## Renovate dependency fixture and hosted setup

[`demo/renovate-prometheus/Chart.yaml`](demo/renovate-prometheus/Chart.yaml) is intentionally a tiny Helm v3 chart with one dependency. [`renovate.json`](renovate.json) enables only Renovate's native `helmv3` manager, disables every Helm dependency by default, and then permits only `prometheus` in that one file to move to exactly `26.0.0`. It disables automerge, the dependency dashboard, and dashboard approval, and requests immediate PR creation. No application templates are needed for dependency extraction.

The repository config must be committed and pushed to `main` before enabling Mend Renovate, so the hosted service sees an existing config instead of starting an onboarding/configuration flow. Then:

1. Open the official Mend Renovate GitHub App installation page and choose **Configure** or **Install**.
2. Select the GitHub account that owns `melnurx/kuberehearse`.
3. Choose **Only select repositories**, select only **melnurx/kuberehearse**, and confirm the installation.
4. Open <https://developer.mend.io/> and sign in with the same GitHub identity.
5. Select the installed `melnurx/kuberehearse` repository.
6. Trigger its Renovate job on demand; do not wait for a schedule.
7. Confirm Renovate opens one PR whose only diff is `prometheus` `25.30.0 → 26.0.0` in the demo `Chart.yaml`.

Do not merge that PR before the judge demo: KubeRehearse discovers open candidates. If the hosted portal presents onboarding instead, stop and verify that `renovate.json` is already present on the repository's remote `main` branch.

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

`/legacy-metrics` returns the same valid text-format body but sends **no `Content-Type` header at all**. It is an explicit demo fixture reproducing the wire behaviour of a legacy third-party exporter. The important result is that deployment and readiness remain green while the behavioural scrape contract fails; the fixture is never used by Kubernetes probes.

The Helm chart includes a single-node Prometheus Deployment and a five-second static scrape. The ordinary chart defaults to Prometheus 3.0.0 and `/metrics`. Rehearsal scenarios override the runtime and scrape configuration per phase.

## Rehearse the Prometheus 2-to-3 breaking change

The regression scenario pins Prometheus 2.55.1 and scrapes `/legacy-metrics`, then upgrades to 3.0.0 without changing that target. Prometheus 2 treats a missing content type as the text protocol; Prometheus 3 rejects it. The expected demo outcome is a failed upgrade check with `up=0`:

```bash
make rehearse-prometheus
```

The remediation scenario starts from the exact same Prometheus 2.55.1 + `/legacy-metrics` baseline, keeps that exporter contract unchanged, then performs the same runtime upgrade with `fallback_scrape_protocol: PrometheusText0.0.4`. It should pass with `up=1` before and after:

```bash
make rehearse-prometheus-fixed
```

Run the same pair on Linux/AMD64 in Daytona:

```bash
make daytona-prometheus
make daytona-prometheus-fixed
```

The first command intentionally exits non-zero after downloading its FAIL evidence. That failure is the product result, not a broken test harness. This demo upgrades the `prom/prometheus` runtime used by KubeRehearse's own chart; it does not claim to upgrade the official Prometheus community Helm chart.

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

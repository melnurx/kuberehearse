"""Minimal FastAPI application used by the KubeRehearse demo chart."""

from __future__ import annotations

import html
import json
import os
import socket
from threading import Lock
import urllib.error
import urllib.parse
import urllib.request

from fastapi import FastAPI, Request, Response
from fastapi.responses import HTMLResponse
from prometheus_client import CONTENT_TYPE_LATEST, Counter, Info, generate_latest

APP_NAME = "kuberehearse-demo"
APP_VERSION = os.getenv("APP_VERSION", "0.1.0")
HOSTNAME = socket.gethostname()
PROMETHEUS_URL = os.getenv(
    "PROMETHEUS_URL", "http://kuberehearse-demo-prometheus:9090"
).rstrip("/")
PROMETHEUS_JOB = os.getenv("PROMETHEUS_JOB", "kuberehearse-demo")


class RequestCount:
    """Small thread-safe in-memory counter for display by the demo app."""

    def __init__(self) -> None:
        self._value = 0
        self._lock = Lock()

    def increment(self) -> int:
        with self._lock:
            self._value += 1
            return self._value

    @property
    def value(self) -> int:
        with self._lock:
            return self._value


request_count = RequestCount()
http_requests = Counter(
    "kuberehearse_http_requests_total",
    "Total HTTP requests handled by the KubeRehearse demo application.",
)
app_info = Info(
    "kuberehearse_app",
    "KubeRehearse demo application information.",
)
app_info.info({"app": APP_NAME, "version": APP_VERSION})

app = FastAPI(title="KubeRehearse Demo", version=APP_VERSION)


@app.middleware("http")
async def count_requests(request: Request, call_next):  # type: ignore[no-untyped-def]
    """Count every request, including probes and metrics scrapes."""

    request_count.increment()
    http_requests.inc()
    return await call_next(request)


@app.get("/", response_class=HTMLResponse)
async def landing_page() -> str:
    """Return the dependency-free demo landing page."""

    version = html.escape(APP_VERSION)
    hostname = html.escape(HOSTNAME)
    requests = request_count.value
    return f"""<!doctype html>
<html lang="en">
  <head>
    <meta charset="utf-8">
    <meta name="viewport" content="width=device-width, initial-scale=1">
    <title>KubeRehearse</title>
    <style>
      :root {{ color-scheme: dark; font-family: Inter, ui-sans-serif, system-ui, sans-serif; }}
      * {{ box-sizing: border-box; }}
      body {{
        margin: 0; min-height: 100vh; display: grid; place-items: center;
        background: radial-gradient(circle at top, #19365d, #08111f 58%);
        color: #f6f8fb; padding: 1.5rem;
      }}
      main {{
        width: min(42rem, 100%); padding: 3rem; border: 1px solid #315278;
        border-radius: 1.25rem; background: rgba(10, 25, 44, .86);
        box-shadow: 0 24px 70px rgba(0, 0, 0, .35);
      }}
      .eyebrow {{ color: #68d7ff; font-weight: 700; letter-spacing: .06em; }}
      h1 {{ margin: .6rem 0; font-size: clamp(2.2rem, 8vw, 4.5rem); line-height: .95; }}
      .alive {{ color: #9cf6c2; font-size: 1.2rem; }}
      dl {{ display: grid; grid-template-columns: auto 1fr; gap: .7rem 1.4rem; margin-top: 2rem; }}
      dt {{ color: #9eb3cb; }}
      dd {{ margin: 0; font-family: ui-monospace, SFMono-Regular, Menlo, monospace; overflow-wrap: anywhere; }}
      nav {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(10rem, 1fr)); gap: .75rem; margin-top: 2.2rem; }}
      a {{
        border: 1px solid #315278; border-radius: .8rem; color: #c8efff;
        padding: .85rem 1rem; text-decoration: none; background: #102945;
      }}
      a:hover {{ border-color: #68d7ff; transform: translateY(-1px); }}
      .prometheus {{ margin-top: 1.4rem; padding: 1rem; border-radius: .8rem; background: #0c1b2e; color: #9eb3cb; }}
      .prometheus strong {{ color: #f6f8fb; }}
      .fixture {{ margin-top: 1rem; color: #9eb3cb; font-size: .86rem; line-height: 1.5; }}
      .fixture strong {{ color: #c8efff; }}
    </style>
  </head>
  <body>
    <main>
      <div class="eyebrow">🚀 Daytona HackSprint · London 2026</div>
      <h1>KubeRehearse</h1>
      <p class="alive">This Kubernetes universe is alive.</p>
      <dl>
        <dt>Version</dt><dd>{version}</dd>
        <dt>Pod / host</dt><dd>{hostname}</dd>
        <dt>Requests</dt><dd>{requests}</dd>
      </dl>
      <nav aria-label="Demo endpoints">
        <a href="/healthz">Health</a>
        <a href="/readyz">Readiness</a>
        <a href="/api/info">App info</a>
        <a href="/metrics">Valid metrics</a>
        <a href="/legacy-metrics">Legacy exporter fixture</a>
        <a href="/api/prometheus/status">Prometheus status</a>
        <a href="/docs">API docs</a>
      </nav>
      <div class="prometheus" id="prometheus-status">
        <strong>Prometheus:</strong> checking scrape target…
      </div>
      <p class="fixture"><strong>Demo fixture:</strong> this endpoint reproduces the wire behaviour of a legacy third-party exporter that omits the metrics Content-Type. It exercises the documented Prometheus 3 compatibility boundary.</p>
    </main>
    <script>
      fetch('/api/prometheus/status')
        .then(response => response.json())
        .then(status => {{
          const target = status.targetUp === true ? 'UP' : status.targetUp === false ? 'DOWN' : 'WAITING';
          const version = status.version ? ` v${{status.version}}` : '';
          document.getElementById('prometheus-status').innerHTML =
            `<strong>Prometheus${{version}}:</strong> legacy scrape target ${{target}}`;
        }})
        .catch(() => {{
          document.getElementById('prometheus-status').innerHTML =
            '<strong>Prometheus:</strong> status unavailable';
        }});
    </script>
  </body>
</html>"""


@app.get("/healthz")
async def health() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/readyz")
async def readiness() -> dict[str, str]:
    return {"status": "ready"}


@app.get("/api/info")
async def info() -> dict[str, str | int]:
    return {
        "app": APP_NAME,
        "version": APP_VERSION,
        "hostname": HOSTNAME,
        "requests": request_count.value,
    }


def _prometheus_json(path: str) -> dict[str, object]:
    request = urllib.request.Request(f"{PROMETHEUS_URL}{path}", method="GET")
    with urllib.request.urlopen(request, timeout=2) as response:
        payload = json.loads(response.read().decode("utf-8"))
    if not isinstance(payload, dict):
        raise ValueError("Prometheus returned a non-object response")
    return payload


@app.get("/api/prometheus/status")
def prometheus_status() -> dict[str, object]:
    """Summarize Prometheus version and the demo scrape target state."""

    query = urllib.parse.urlencode({"query": f'up{{job="{PROMETHEUS_JOB}"}}'})
    try:
        build = _prometheus_json("/api/v1/status/buildinfo")
        result = _prometheus_json(f"/api/v1/query?{query}")
        build_data = build.get("data", {})
        version = build_data.get("version") if isinstance(build_data, dict) else None
        result_data = result.get("data", {})
        series = result_data.get("result", []) if isinstance(result_data, dict) else []
        sample = series[0].get("value") if series and isinstance(series[0], dict) else None
        sample_value = sample[1] if isinstance(sample, list) and len(sample) > 1 else None
        target_up = sample_value == "1" if sample_value is not None else None
        return {
            "available": True,
            "version": version,
            "job": PROMETHEUS_JOB,
            "targetUp": target_up,
            "sample": sample_value,
        }
    except (OSError, ValueError, json.JSONDecodeError, urllib.error.URLError) as error:
        return {
            "available": False,
            "version": None,
            "job": PROMETHEUS_JOB,
            "targetUp": None,
            "error": str(error),
        }


@app.get("/metrics")
async def metrics() -> Response:
    """Expose standards-compliant Prometheus metrics."""

    return Response(content=generate_latest(), media_type=CONTENT_TYPE_LATEST)


@app.get("/legacy-metrics")
async def legacy_metrics() -> Response:
    """Reproduce a legacy third-party exporter's wire behaviour.

    This explicit demo fixture omits Content-Type to exercise the documented
    Prometheus 3 compatibility boundary. It is never a Kubernetes probe.
    """

    # With media_type left as None, Starlette sends no Content-Type header.
    return Response(content=generate_latest())

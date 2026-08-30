"""Judge-facing KubeRehearse Control Room."""

from __future__ import annotations

from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import HTMLResponse

from kuberehearse.fleet import DemoAlreadyRunning, DemoFleet


CONTROL_ROOM_HTML = Path(__file__).with_name("control_room.html")


def create_app(
    fleet: DemoFleet | None = None,
    *,
    workdir: Path | None = None,
) -> FastAPI:
    demo_fleet = fleet or DemoFleet(workdir=workdir or Path.cwd())
    app = FastAPI(
        title="KubeRehearse Control Room",
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
    )
    app.state.demo_fleet = demo_fleet

    @app.get("/", response_class=HTMLResponse)
    def control_room() -> str:
        return CONTROL_ROOM_HTML.read_text(encoding="utf-8")

    @app.post("/api/demo/start", status_code=202)
    def start_demo() -> dict[str, object]:
        try:
            return demo_fleet.start()
        except DemoAlreadyRunning as error:
            raise HTTPException(status_code=409, detail=str(error)) from error

    @app.get("/api/demo")
    def demo_state() -> dict[str, object]:
        return demo_fleet.snapshot()

    @app.get("/api/demo/jobs/{job_id}")
    def demo_job(job_id: str) -> dict[str, object]:
        job = demo_fleet.job_snapshot(job_id)
        if job is None:
            raise HTTPException(status_code=404, detail="unknown universe")
        return job

    @app.get("/api/demo/jobs/{job_id}/report")
    def demo_report(job_id: str) -> dict[str, object]:
        report = demo_fleet.report(job_id)
        if report is None:
            raise HTTPException(status_code=404, detail="report not available")
        return report

    return app


app = create_app()


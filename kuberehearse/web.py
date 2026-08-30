"""Judge-facing KubeRehearse Control Room."""

from __future__ import annotations

from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import HTMLResponse
from pydantic import BaseModel

from kuberehearse.fleet import DemoAlreadyRunning, DemoFleet
from kuberehearse.github_candidate import (
    CandidateValidationError,
    GitHubUnavailable,
    UpgradeCandidateService,
)


CONTROL_ROOM_HTML = Path(__file__).with_name("control_room.html")


class StartDemoRequest(BaseModel):
    prNumber: int
    headSha: str


def create_app(
    fleet: DemoFleet | None = None,
    *,
    workdir: Path | None = None,
    candidate_service: UpgradeCandidateService | None = None,
) -> FastAPI:
    demo_fleet = fleet or DemoFleet(workdir=workdir or Path.cwd())
    candidates = candidate_service or UpgradeCandidateService()
    app = FastAPI(
        title="KubeRehearse Control Room",
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
    )
    app.state.demo_fleet = demo_fleet
    app.state.candidate_service = candidates

    @app.get("/", response_class=HTMLResponse)
    def control_room() -> str:
        return CONTROL_ROOM_HTML.read_text(encoding="utf-8")

    @app.get("/api/candidate")
    def candidate() -> dict[str, object]:
        return candidates.snapshot()

    @app.post("/api/demo/start", status_code=202)
    def start_demo(request: StartDemoRequest) -> dict[str, object]:
        try:
            selected = candidates.validate(request.prNumber, request.headSha)
            return demo_fleet.start(selected.to_dict())
        except CandidateValidationError as error:
            raise HTTPException(status_code=409, detail=str(error)) from error
        except GitHubUnavailable as error:
            raise HTTPException(status_code=503, detail=str(error)) from error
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

"""FastAPI application exposing ReviewLens pipeline endpoints for Render deployment."""

from __future__ import annotations

import datetime as dt
import os
import tempfile
from pathlib import Path
from typing import Annotated

from fastapi import Depends, FastAPI, File, Form, Header, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware

from src.analyze import LLMClientError, PipelineVerificationError
from src.api.schemas import (
    ConfigSummaryResponse,
    DeliverRunRequest,
    GenerateRunRequest,
    HealthResponse,
    JobStatusResponse,
    RunDetailResponse,
    RunSummaryItem,
)
from src.api.service import (
    ApiRuntime,
    JobManager,
    execute_deliver,
    execute_generate,
    get_config_summary,
    get_health,
    get_run_detail,
    list_runs,
)
from src.deliver import DeliveryError, DuplicateDeliveryError
from src.ingest import PublicFetchError, load_from_paths
from src.sanitize import InsufficientDataError
from src.verify import AuditReport


def _cors_origins() -> list[str]:
    raw = os.environ.get("CORS_ORIGINS", "").strip()
    if raw:
        return [origin.strip() for origin in raw.split(",") if origin.strip()]
    return ["http://localhost:3000", "http://127.0.0.1:3000"]


def _verify_api_key(x_api_key: str | None = Header(default=None)) -> None:
    expected = os.environ.get("REVIEWLENS_API_KEY", "").strip()
    if expected and x_api_key != expected:
        raise HTTPException(status_code=401, detail="Invalid or missing X-API-Key header.")


def _map_domain_error(exc: Exception) -> HTTPException:
    if isinstance(exc, FileNotFoundError):
        return HTTPException(status_code=404, detail=str(exc))
    if isinstance(exc, DuplicateDeliveryError):
        return HTTPException(status_code=409, detail=str(exc))
    if isinstance(exc, (InsufficientDataError, ValueError)):
        return HTTPException(status_code=422, detail=str(exc))
    if isinstance(exc, (PipelineVerificationError, PublicFetchError, LLMClientError, DeliveryError)):
        return HTTPException(status_code=502, detail=str(exc))
    return HTTPException(status_code=500, detail=str(exc))


def create_app(runtime: ApiRuntime | None = None) -> FastAPI:
    """Create and configure the FastAPI application."""
    active_runtime = runtime or ApiRuntime()
    jobs = JobManager()

    app = FastAPI(
        title="ReviewLens AI Agent API",
        version="0.1.0",
        description="Weekly Groww app review pulse pipeline API with MCP delivery.",
    )

    origin_regex = os.environ.get("CORS_ORIGIN_REGEX", r"https://.*\.vercel\.app")
    app.add_middleware(
        CORSMiddleware,
        allow_origins=_cors_origins(),
        allow_origin_regex=origin_regex or None,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @app.get("/health", response_model=HealthResponse)
    def health() -> HealthResponse:
        return get_health(active_runtime)

    @app.get(
        "/api/config",
        response_model=ConfigSummaryResponse,
        dependencies=[Depends(_verify_api_key)],
    )
    def config_summary() -> ConfigSummaryResponse:
        return get_config_summary(active_runtime)

    @app.get(
        "/api/runs",
        response_model=list[RunSummaryItem],
        dependencies=[Depends(_verify_api_key)],
    )
    def runs_list() -> list[RunSummaryItem]:
        return list_runs(active_runtime)

    @app.get(
        "/api/runs/{run_id}",
        response_model=RunDetailResponse,
        dependencies=[Depends(_verify_api_key)],
    )
    def run_detail(run_id: str) -> RunDetailResponse:
        try:
            return get_run_detail(run_id, active_runtime)
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.get(
        "/api/runs/{run_id}/audit",
        response_model=AuditReport,
        dependencies=[Depends(_verify_api_key)],
    )
    def run_audit(run_id: str) -> AuditReport:
        try:
            return get_run_detail(run_id, active_runtime).audit
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.post(
        "/api/runs/generate",
        response_model=RunDetailResponse,
        dependencies=[Depends(_verify_api_key)],
    )
    def generate_run(payload: GenerateRunRequest) -> RunDetailResponse:
        try:
            return execute_generate(payload, active_runtime)
        except (
            FileNotFoundError,
            DuplicateDeliveryError,
            InsufficientDataError,
            PipelineVerificationError,
            PublicFetchError,
            LLMClientError,
            DeliveryError,
            ValueError,
        ) as exc:
            raise _map_domain_error(exc) from exc

    @app.post(
        "/api/jobs/generate",
        response_model=JobStatusResponse,
        dependencies=[Depends(_verify_api_key)],
    )
    def start_generate_job(payload: GenerateRunRequest) -> JobStatusResponse:
        return jobs.submit_generate(payload, active_runtime)

    @app.get(
        "/api/jobs/{job_id}",
        response_model=JobStatusResponse,
        dependencies=[Depends(_verify_api_key)],
    )
    def job_status(job_id: str) -> JobStatusResponse:
        job = jobs.get(job_id)
        if job is None:
            raise HTTPException(status_code=404, detail=f"Job '{job_id}' not found.")
        return job

    @app.post(
        "/api/runs/upload",
        response_model=RunDetailResponse,
        dependencies=[Depends(_verify_api_key)],
    )
    def upload_and_generate(
        files: Annotated[list[UploadFile], File(...)],
        window_weeks: Annotated[int, Form()] = 12,
        run_date: Annotated[str | None, Form()] = None,
        deliver: Annotated[bool, Form()] = False,
        force: Annotated[bool, Form()] = False,
    ) -> RunDetailResponse:
        if not files:
            raise HTTPException(status_code=422, detail="At least one .csv or .json file is required.")

        parsed_date = dt.date.fromisoformat(run_date) if run_date else None
        req = GenerateRunRequest(
            source="sample",
            window_weeks=window_weeks,
            run_date=parsed_date,
            deliver=deliver,
            force=force,
        )
        try:
            with tempfile.TemporaryDirectory() as tmp_dir:
                saved_paths: list[Path] = []
                for idx, upload in enumerate(files):
                    suffix = Path(upload.filename or f"upload_{idx}.json").suffix.lower()
                    if suffix not in {".json", ".csv"}:
                        raise HTTPException(
                            status_code=422,
                            detail=f"Unsupported file type '{suffix}'; upload .csv or .json only.",
                        )
                    dest = Path(tmp_dir) / f"export_{idx}{suffix}"
                    dest.write_bytes(upload.file.read())
                    saved_paths.append(dest)
                uploaded_reviews, _ = load_from_paths(saved_paths, default_store="play_store")
            return execute_generate(req, active_runtime, uploaded_reviews=uploaded_reviews)
        except HTTPException:
            raise
        except (
            FileNotFoundError,
            DuplicateDeliveryError,
            InsufficientDataError,
            PipelineVerificationError,
            PublicFetchError,
            LLMClientError,
            DeliveryError,
            ValueError,
        ) as exc:
            raise _map_domain_error(exc) from exc

    @app.post(
        "/api/runs/{run_id}/deliver",
        response_model=RunDetailResponse,
        dependencies=[Depends(_verify_api_key)],
    )
    def deliver_run(run_id: str, payload: DeliverRunRequest | None = None) -> RunDetailResponse:
        req = payload or DeliverRunRequest()
        try:
            return execute_deliver(run_id, active_runtime, force=req.force)
        except (
            FileNotFoundError,
            DuplicateDeliveryError,
            DeliveryError,
            ValueError,
        ) as exc:
            raise _map_domain_error(exc) from exc

    return app


app = create_app()

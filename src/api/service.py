"""Backend orchestration service and background job manager for ReviewLens API."""

from __future__ import annotations

import datetime as dt
import json
import os
import threading
import uuid
from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from src.analyze import LLMClient, analyze_from_raw, build_llm_client
from src.api.schemas import (
    ConfigSummaryResponse,
    GenerateRunRequest,
    HealthResponse,
    JobStatusResponse,
    RunDetailResponse,
    RunSummaryItem,
)
from src.config import (
    AppSettings,
    McpServersConfig,
    PipelineSettings,
    load_mcp_config,
    load_mcp_config_from_env,
    load_settings,
)
from src.deliver import (
    DocsPort,
    GmailPort,
    McpDocsAdapter,
    McpGmailAdapter,
    deliver_pulse,
    generate_run_id,
    load_receipt,
    load_run_pulse,
)
from src.ingest import (
    fetch_app_store_rss,
    fetch_play_store_public,
    load_from_path,
    save_public_snapshot,
)
from src.models import SanitizedReview
from src.verify import audit_run_artifacts, render_google_doc_pulse

DEFAULT_SAMPLE_FIXTURE = Path("tests/fixtures/sample_reviews.json")
DEFAULT_SETTINGS_PATH = Path("config/settings.json")
FALLBACK_SETTINGS_PATH = Path("config/settings.example.json")
DEFAULT_MCP_CONFIG_PATH = Path("config/mcp_servers.json")
DEFAULT_ENV_PATH = Path(".env")


@dataclass
class ApiRuntime:
    """Configurable runtime paths and optional test doubles for the FastAPI app."""

    artifacts_dir: Path = Path("artifacts")
    settings_path: Path | None = None
    mcp_config_path: Path | None = None
    env_path: Path | None = DEFAULT_ENV_PATH
    sample_fixture_path: Path = DEFAULT_SAMPLE_FIXTURE
    src_root: Path = Path("src")
    llm_client: LLMClient | None = None
    docs_port: DocsPort | None = None
    gmail_port: GmailPort | None = None


def resolve_settings(runtime: ApiRuntime) -> AppSettings:
    """Load AppSettings from config/settings.json or fallback example + .env/env vars."""
    if runtime.settings_path is not None:
        cfg_path = runtime.settings_path
    elif DEFAULT_SETTINGS_PATH.exists():
        cfg_path = DEFAULT_SETTINGS_PATH
    else:
        cfg_path = FALLBACK_SETTINGS_PATH

    env_path = runtime.env_path if runtime.env_path and runtime.env_path.exists() else None
    return load_settings(cfg_path, env_path=env_path)


def resolve_mcp_config(runtime: ApiRuntime) -> McpServersConfig | None:
    """Load MCP config from disk if present, otherwise synthesize from Render/env vars."""
    if runtime.mcp_config_path is not None and runtime.mcp_config_path.exists():
        return load_mcp_config(runtime.mcp_config_path)
    if DEFAULT_MCP_CONFIG_PATH.exists():
        return load_mcp_config(DEFAULT_MCP_CONFIG_PATH)
    return load_mcp_config_from_env()


def resolve_ports(runtime: ApiRuntime) -> tuple[DocsPort, GmailPort]:
    """Return injected ports or construct live MCP adapters from resolved config."""
    if runtime.docs_port is not None and runtime.gmail_port is not None:
        return runtime.docs_port, runtime.gmail_port

    mcp_cfg = resolve_mcp_config(runtime)
    if mcp_cfg is None:
        raise FileNotFoundError(
            "MCP server configuration not found. Configure config/mcp_servers.json or "
            "set MCP_SERVER_URL + MCP_AUTH_TOKEN environment variables."
        )
    return (
        runtime.docs_port or McpDocsAdapter(mcp_cfg.google_docs),
        runtime.gmail_port or McpGmailAdapter(mcp_cfg.gmail),
    )


def get_health(runtime: ApiRuntime) -> HealthResponse:
    """Compute safe readiness status for Render /health checks."""
    settings = resolve_settings(runtime)
    mcp_cfg = resolve_mcp_config(runtime)
    groq_ok = bool(os.environ.get("GROQ_API_KEY", "").strip()) or runtime.llm_client is not None
    mcp_ok = mcp_cfg is not None or (
        runtime.docs_port is not None and runtime.gmail_port is not None
    )
    recipient_ok = settings.delivery.recipient_alias != "me@example.com"
    return HealthResponse(
        product=settings.product.name,
        model=settings.llm.model,
        groq_configured=groq_ok,
        mcp_configured=mcp_ok,
        recipient_configured=recipient_ok,
    )


def get_config_summary(runtime: ApiRuntime) -> ConfigSummaryResponse:
    """Return non-secret application settings for the UI."""
    settings = resolve_settings(runtime)
    health = get_health(runtime)
    return ConfigSummaryResponse(
        product_name=settings.product.name,
        play_store_id=settings.product.play_store_id,
        app_store_id=settings.product.app_store_id,
        window_weeks=settings.pipeline.window_weeks,
        max_themes=settings.pipeline.max_themes,
        top_themes=settings.pipeline.top_themes,
        max_words=settings.pipeline.max_words,
        llm_provider=settings.llm.provider,
        llm_model=settings.llm.model,
        mcp_configured=health.mcp_configured,
        recipient_configured=health.recipient_configured,
    )


def list_runs(runtime: ApiRuntime) -> list[RunSummaryItem]:
    """List persisted runs sorted newest first."""
    runs_root = runtime.artifacts_dir / "runs"
    if not runs_root.exists():
        return []

    items: list[RunSummaryItem] = []
    for run_dir in runs_root.iterdir():
        if not run_dir.is_dir():
            continue
        try:
            pulse = load_run_pulse(run_dir)
        except (FileNotFoundError, ValueError):
            continue
        receipt = load_receipt(run_dir)
        items.append(
            RunSummaryItem(
                run_id=run_dir.name,
                window_start=pulse.window_start,
                window_end=pulse.window_end,
                total_reviews_analyzed=pulse.total_reviews_analyzed,
                avg_rating=pulse.avg_rating,
                word_count=pulse.word_count,
                status=receipt.status if receipt else "dry_run",
                dry_run=receipt.dry_run if receipt else True,
                executed_at=receipt.executed_at if receipt else None,
                doc_url=receipt.doc_url if receipt else None,
                gmail_draft_id=receipt.gmail_draft_id if receipt else None,
                top_themes=pulse.top_themes,
            )
        )

    items.sort(
        key=lambda item: (
            item.executed_at or dt.datetime.min.replace(tzinfo=dt.UTC),
            item.run_id,
        ),
        reverse=True,
    )
    return items


def get_run_detail(run_id: str, runtime: ApiRuntime) -> RunDetailResponse:
    """Load full run artifacts, structured Google Doc preview, and audit report."""
    run_dir = runtime.artifacts_dir / "runs" / run_id
    if not run_dir.exists():
        raise FileNotFoundError(f"Run '{run_id}' not found.")

    settings = resolve_settings(runtime)
    pulse = load_run_pulse(run_dir)
    themes_path = run_dir / "themes.json"
    themes_data: dict[str, Any] = (
        json.loads(themes_path.read_text(encoding="utf-8"))
        if themes_path.exists()
        else {"all_themes": [t.model_dump(mode="json") for t in pulse.all_themes]}
    )
    receipt = load_receipt(run_dir)
    doc_preview = render_google_doc_pulse(pulse, product_name=settings.product.name)
    src_root = runtime.src_root if runtime.src_root.exists() else None
    audit = audit_run_artifacts(run_dir, src_root=src_root)
    return RunDetailResponse(
        run_id=run_id,
        pulse=pulse,
        themes=themes_data,
        receipt=receipt,
        doc_preview=doc_preview,
        audit=audit,
    )


def _parse_play_lang_country(settings: AppSettings) -> tuple[str, str]:
    hl = settings.product.play_store_hl
    if "_" in hl:
        lang, country = hl.split("_", 1)
        return lang.lower(), country.lower()
    return hl.lower(), settings.product.app_store_country.lower()


def _ingest_for_request(
    req: GenerateRunRequest,
    settings: AppSettings,
    runtime: ApiRuntime,
    run_date: dt.date,
) -> list[SanitizedReview]:
    if req.source == "sample":
        reviews, _ = load_from_path(runtime.sample_fixture_path, default_store="play_store")
        return reviews

    cutoff = run_date - dt.timedelta(weeks=req.window_weeks)
    app_reviews, _ = fetch_app_store_rss(
        app_id=settings.product.app_store_id,
        country=settings.product.app_store_country,
        cutoff_date=cutoff,
        max_pages=req.app_pages,
        allow_partial=req.allow_partial,
    )
    lang, country = _parse_play_lang_country(settings)
    play_reviews, _ = fetch_play_store_public(
        package_id=settings.product.play_store_id,
        lang=lang,
        country=country,
        cutoff_date=cutoff,
        max_pages=req.play_pages,
        allow_partial=req.allow_partial,
    )
    combined = [*app_reviews, *play_reviews]
    save_public_snapshot(combined, runtime.artifacts_dir / "cache", run_date)
    return combined


def execute_generate(
    req: GenerateRunRequest,
    runtime: ApiRuntime,
    *,
    uploaded_reviews: Sequence[SanitizedReview] | None = None,
    stage_cb: Callable[[str], None] | None = None,
) -> RunDetailResponse:
    """Execute Stages 1-4 (and optionally Stage 5 delivery) synchronously."""
    settings = resolve_settings(runtime)
    validated_pipeline = PipelineSettings.model_validate(
        {**settings.pipeline.model_dump(), "window_weeks": req.window_weeks}
    )
    settings = settings.model_copy(update={"pipeline": validated_pipeline})
    run_date = req.run_date or dt.date.today()

    if stage_cb:
        stage_cb("ingesting")
    if uploaded_reviews is not None:
        raw_reviews = list(uploaded_reviews)
    else:
        raw_reviews = _ingest_for_request(req, settings, runtime, run_date)

    if stage_cb:
        stage_cb("analyzing")
    llm_client = runtime.llm_client or build_llm_client(settings.llm)
    pulse, _ = analyze_from_raw(
        raw_reviews,
        llm_client,
        settings,
        run_date=run_date,
        window_weeks=req.window_weeks,
    )
    run_id = generate_run_id(pulse)

    docs_port: DocsPort | None = None
    gmail_port: GmailPort | None = None
    if req.deliver:
        if stage_cb:
            stage_cb("delivering")
        docs_port, gmail_port = resolve_ports(runtime)

    deliver_pulse(
        pulse,
        run_id=run_id,
        artifacts_dir=runtime.artifacts_dir,
        settings=settings,
        docs_port=docs_port,
        gmail_port=gmail_port,
        dry_run=not req.deliver,
        force=req.force,
    )
    if stage_cb:
        stage_cb("completed")
    return get_run_detail(run_id, runtime)


def execute_deliver(
    run_id: str,
    runtime: ApiRuntime,
    *,
    force: bool = False,
) -> RunDetailResponse:
    """Deliver an existing verified run to Google Docs and Gmail Draft."""
    run_dir = runtime.artifacts_dir / "runs" / run_id
    pulse = load_run_pulse(run_dir)
    settings = resolve_settings(runtime)
    docs_port, gmail_port = resolve_ports(runtime)
    deliver_pulse(
        pulse,
        run_id=run_id,
        artifacts_dir=runtime.artifacts_dir,
        settings=settings,
        docs_port=docs_port,
        gmail_port=gmail_port,
        dry_run=False,
        force=force,
    )
    return get_run_detail(run_id, runtime)


@dataclass
class JobManager:
    """In-memory background job runner to prevent HTTP proxy timeouts on long runs."""

    max_workers: int = 2
    _lock: threading.Lock = field(default_factory=threading.Lock)
    _jobs: dict[str, JobStatusResponse] = field(default_factory=dict)
    _executor: ThreadPoolExecutor = field(init=False)

    def __post_init__(self) -> None:
        self._executor = ThreadPoolExecutor(max_workers=self.max_workers)

    def submit_generate(
        self,
        req: GenerateRunRequest,
        runtime: ApiRuntime,
        *,
        uploaded_reviews: Sequence[SanitizedReview] | None = None,
    ) -> JobStatusResponse:
        now = dt.datetime.now(dt.UTC)
        job_id = uuid.uuid4().hex[:12]
        job = JobStatusResponse(
            job_id=job_id,
            status="queued",
            stage="queued",
            created_at=now,
            updated_at=now,
        )
        with self._lock:
            self._jobs[job_id] = job

        def _update(stage: str) -> None:
            with self._lock:
                current = self._jobs[job_id]
                self._jobs[job_id] = current.model_copy(
                    update={
                        "status": "running",
                        "stage": stage,
                        "updated_at": dt.datetime.now(dt.UTC),
                    }
                )

        def _worker() -> None:
            try:
                detail = execute_generate(
                    req,
                    runtime,
                    uploaded_reviews=uploaded_reviews,
                    stage_cb=_update,
                )
                with self._lock:
                    current = self._jobs[job_id]
                    self._jobs[job_id] = current.model_copy(
                        update={
                            "status": "completed",
                            "stage": "completed",
                            "run_id": detail.run_id,
                            "result": detail,
                            "updated_at": dt.datetime.now(dt.UTC),
                        }
                    )
            except Exception as exc:  # noqa: BLE001
                with self._lock:
                    current = self._jobs[job_id]
                    self._jobs[job_id] = current.model_copy(
                        update={
                            "status": "failed",
                            "stage": "failed",
                            "error": str(exc),
                            "updated_at": dt.datetime.now(dt.UTC),
                        }
                    )

        self._executor.submit(_worker)
        return job

    def get(self, job_id: str) -> JobStatusResponse | None:
        with self._lock:
            return self._jobs.get(job_id)

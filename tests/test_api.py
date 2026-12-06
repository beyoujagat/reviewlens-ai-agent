"""Tests for FastAPI backend endpoints, job runner, upload flow, and Render env config."""

from __future__ import annotations

import time
from pathlib import Path

from fastapi.testclient import TestClient

from src.analyze import MockLLMClient
from src.api import ApiRuntime, create_app
from src.config import load_mcp_config_from_env
from tests.test_deliver import _FakeDocsPort, _FakeGmailPort
from tests.test_pipeline_dry_run import _build_happy_handler

REPO_ROOT = Path(__file__).resolve().parent.parent
FIXTURES_DIR = REPO_ROOT / "tests" / "fixtures"


def _make_client(tmp_path: Path) -> tuple[TestClient, _FakeDocsPort, _FakeGmailPort]:
    docs = _FakeDocsPort()
    gmail = _FakeGmailPort()
    runtime = ApiRuntime(
        artifacts_dir=tmp_path,
        settings_path=REPO_ROOT / "config" / "settings.example.json",
        mcp_config_path=REPO_ROOT / "config" / "mcp_servers.example.json",
        env_path=None,
        sample_fixture_path=FIXTURES_DIR / "sample_reviews.json",
        src_root=REPO_ROOT / "src",
        llm_client=MockLLMClient(handler=_build_happy_handler()),
        docs_port=docs,
        gmail_port=gmail,
    )
    app = create_app(runtime)
    return TestClient(app), docs, gmail


def test_health_and_config_endpoints(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.delenv("REVIEWLENS_API_KEY", raising=False)
    client, _, _ = _make_client(tmp_path)

    health = client.get("/health")
    assert health.status_code == 200
    body = health.json()
    assert body["status"] == "ok"
    assert body["product"] == "Groww"
    assert body["mcp_configured"] is True

    cfg = client.get("/api/config")
    assert cfg.status_code == 200
    assert cfg.json()["llm_model"] == "openai/gpt-oss-120b"


def test_generate_list_detail_audit_and_deliver_flow(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.delenv("REVIEWLENS_API_KEY", raising=False)
    client, docs, gmail = _make_client(tmp_path)

    gen = client.post(
        "/api/runs/generate",
        json={
            "source": "sample",
            "window_weeks": 12,
            "run_date": "2026-12-05",
            "deliver": False,
        },
    )
    assert gen.status_code == 200
    detail = gen.json()
    run_id = detail["run_id"]
    assert detail["receipt"]["status"] == "dry_run"
    assert detail["audit"]["passed"] is True
    assert "TOP 3 THEMES & VOLUME CHART" in detail["doc_preview"]
    assert docs.calls == []
    assert gmail.calls == []

    listed = client.get("/api/runs")
    assert listed.status_code == 200
    assert len(listed.json()) == 1
    assert listed.json()[0]["run_id"] == run_id

    fetched = client.get(f"/api/runs/{run_id}")
    assert fetched.status_code == 200
    assert fetched.json()["run_id"] == run_id

    delivered = client.post(f"/api/runs/{run_id}/deliver", json={"force": False})
    assert delivered.status_code == 200
    del_body = delivered.json()
    assert del_body["receipt"]["status"] == "delivered"
    assert del_body["receipt"]["doc_url"] == "https://docs.google.com/document/d/doc_abc123/edit"
    assert del_body["receipt"]["gmail_draft_id"] == "draft_xyz789"
    assert len(docs.calls) == 1
    assert len(gmail.calls) == 1

    audit = client.get(f"/api/runs/{run_id}/audit")
    assert audit.status_code == 200
    assert audit.json()["passed"] is True


def test_background_job_and_upload_and_api_key_guard(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("REVIEWLENS_API_KEY", "secret-ui-key")
    client, _, _ = _make_client(tmp_path)

    # Missing API key blocked on /api/*, allowed on /health
    assert client.get("/health").status_code == 200
    assert client.get("/api/runs").status_code == 401

    headers = {"X-API-Key": "secret-ui-key"}
    job_resp = client.post(
        "/api/jobs/generate",
        headers=headers,
        json={"source": "sample", "window_weeks": 12, "run_date": "2026-12-05"},
    )
    assert job_resp.status_code == 200
    job_id = job_resp.json()["job_id"]

    status_body = None
    for _ in range(50):
        poll = client.get(f"/api/jobs/{job_id}", headers=headers)
        assert poll.status_code == 200
        status_body = poll.json()
        if status_body["status"] in {"completed", "failed"}:
            break
        time.sleep(0.05)

    assert status_body is not None
    assert status_body["status"] == "completed"
    assert status_body["result"]["audit"]["passed"] is True

    # Multipart CSV upload endpoint
    csv_bytes = (FIXTURES_DIR / "sample_play_console.csv").read_bytes()
    upload_resp = client.post(
        "/api/runs/upload",
        headers=headers,
        files={"files": ("play.csv", csv_bytes, "text/csv")},
        data={"window_weeks": "12", "run_date": "2026-12-05", "deliver": "false"},
    )
    assert upload_resp.status_code == 200
    assert upload_resp.json()["audit"]["passed"] is True


def test_load_mcp_config_from_env_builds_render_streamable_http() -> None:
    cfg = load_mcp_config_from_env(
        {
            "MCP_SERVER_URL": "https://google-workspace-mcp-xi.vercel.app/mcp",
            "MCP_AUTH_TOKEN": "tok-abc",
            "GOOGLE_DRIVE_FOLDER_ID": "folder_123",
        }
    )
    assert cfg is not None
    assert cfg.google_docs.transport == "streamable_http"
    assert cfg.google_docs.tools.create_doc.extra_args == {"folderId": "folder_123"}
    assert cfg.google_docs.headers == {"Authorization": "Bearer ${MCP_AUTH_TOKEN}"}
    assert cfg.gmail.tools.create_draft.name == "reviewlens_draft_create"

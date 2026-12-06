"""Tests for Phase 0 JSON settings, .env overrides, and MCP config validation."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from src.config import load_mcp_config, load_settings

REPO_ROOT = Path(__file__).resolve().parent.parent


def test_load_example_settings() -> None:
    settings = load_settings(REPO_ROOT / "config" / "settings.example.json", environ={})
    assert settings.product.play_store_id == "com.nextbillion.groww"
    assert settings.pipeline.window_weeks == 12
    assert settings.pipeline.max_themes == 5
    assert settings.pipeline.top_themes == 3
    assert settings.pipeline.max_words == 250
    assert settings.pipeline.batch_size == 20
    assert settings.pipeline.taxonomy_sample_size == 60
    assert settings.llm.provider == "groq"
    assert settings.llm.model == "openai/gpt-oss-120b"
    assert settings.llm.rpm_limit == 30
    assert settings.llm.tpm_limit == 8000


def test_load_example_mcp_config() -> None:
    mcp_cfg = load_mcp_config(REPO_ROOT / "config" / "mcp_servers.example.json")
    assert mcp_cfg.google_docs.tools.create_doc.name == "create_document"
    assert mcp_cfg.gmail.tools.create_draft.name == "create_draft"


@pytest.mark.parametrize(
    "overrides",
    [
        {"window_weeks": 7},
        {"window_weeks": 15},
        {"max_themes": 6},
        {"top_themes": 4},
        {"max_themes": 2, "top_themes": 3},
        {"max_words": 300},
        {"max_words": 200, "target_draft_words": 220},
    ],
)
def test_pipeline_settings_reject_out_of_bounds(tmp_path: Path, overrides: dict[str, int]) -> None:
    base = json.loads(
        (REPO_ROOT / "config" / "settings.example.json").read_text(encoding="utf-8")
    )
    base["pipeline"].update(overrides)
    bad_path = tmp_path / "bad_settings.json"
    bad_path.write_text(json.dumps(base), encoding="utf-8")

    with pytest.raises(ValidationError):
        load_settings(bad_path, environ={})


def test_settings_reject_non_mapping(tmp_path: Path) -> None:
    bad_path = tmp_path / "list_settings.json"
    bad_path.write_text('["item1", "item2"]', encoding="utf-8")

    with pytest.raises(TypeError, match="JSON object"):
        load_settings(bad_path, environ={})


def test_dotenv_and_environ_recipient_override(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("REVIEWLENS_RECIPIENT_ALIAS", raising=False)

    env_file = tmp_path / ".env"
    env_file.write_text(
        "# Comment line\n"
        'REVIEWLENS_RECIPIENT_ALIAS="pulse@groww-team.example"\n'
        "GROQ_API_KEY=\n",
        encoding="utf-8",
    )

    # .env sets recipient_alias when environ doesn't override it
    settings_from_env_file = load_settings(
        REPO_ROOT / "config" / "settings.example.json",
        env_path=env_file,
        environ={},
    )
    assert settings_from_env_file.delivery.recipient_alias == "pulse@groww-team.example"

    # Explicit environ takes precedence over .env
    settings_from_environ = load_settings(
        REPO_ROOT / "config" / "settings.example.json",
        env_path=env_file,
        environ={"REVIEWLENS_RECIPIENT_ALIAS": "override@groww-team.example"},
    )
    assert settings_from_environ.delivery.recipient_alias == "override@groww-team.example"


def test_invalid_env_override_rejected_by_pydantic(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("REVIEWLENS_RECIPIENT_ALIAS", raising=False)
    env_file = tmp_path / ".env"
    env_file.write_text("REVIEWLENS_RECIPIENT_ALIAS=ab\n", encoding="utf-8")

    with pytest.raises(ValidationError):
        load_settings(
            REPO_ROOT / "config" / "settings.example.json",
            env_path=env_file,
            environ={},
        )


def test_mcp_config_validates_transport_requirements(tmp_path: Path) -> None:
    raw = json.loads(
        (REPO_ROOT / "config" / "mcp_servers.example.json").read_text(encoding="utf-8")
    )
    raw["gmail"]["command"] = None
    bad_mcp = tmp_path / "bad_mcp.json"
    bad_mcp.write_text(json.dumps(raw), encoding="utf-8")

    with pytest.raises(ValidationError):
        load_mcp_config(bad_mcp)

    raw["gmail"]["transport"] = "sse"
    raw["gmail"]["url"] = None
    bad_mcp.write_text(json.dumps(raw), encoding="utf-8")

    with pytest.raises(ValidationError):
        load_mcp_config(bad_mcp)

    # streamable_http with url and two-step create_doc (content_arg: null) validates cleanly
    raw["gmail"]["transport"] = "streamable_http"
    raw["gmail"]["url"] = "https://example.vercel.app/mcp"
    raw["google_docs"]["transport"] = "streamable_http"
    raw["google_docs"]["url"] = "https://example.vercel.app/mcp"
    raw["google_docs"]["tools"]["create_doc"]["content_arg"] = None
    good_mcp = tmp_path / "streamable_mcp.json"
    good_mcp.write_text(json.dumps(raw), encoding="utf-8")
    loaded = load_mcp_config(good_mcp)
    assert loaded.google_docs.transport == "streamable_http"
    assert loaded.google_docs.tools.create_doc.content_arg is None

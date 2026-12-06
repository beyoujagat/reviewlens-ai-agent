"""Configuration schemas and loaders for JSON settings, .env overrides, and MCP servers."""

from __future__ import annotations

import json
import os
from collections.abc import Mapping
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, Field, model_validator


class ProductSettings(BaseModel):
    """Target app store identifiers."""

    name: str = Field(default="Groww", min_length=1)
    play_store_id: str = Field(default="com.nextbillion.groww", min_length=1)
    play_store_hl: str = Field(default="en_IN", min_length=1)
    app_store_id: str = Field(default="1404871703", min_length=1)
    app_store_country: str = Field(default="in", min_length=2, max_length=5)


class PipelineSettings(BaseModel):
    """Hard bounds enforcing problemStatement.md constraints."""

    window_weeks: int = Field(default=12, ge=8, le=12)
    max_themes: int = Field(default=5, ge=1, le=5)
    top_themes: int = Field(default=3, ge=1, le=3)
    quote_count: int = Field(default=3, ge=3, le=3)
    action_count: int = Field(default=3, ge=3, le=3)
    max_words: int = Field(default=250, ge=50, le=250)
    target_draft_words: int = Field(default=220, ge=50, le=250)
    batch_size: int = Field(default=20, ge=1, le=200)
    taxonomy_sample_size: int = Field(default=60, ge=10, le=120)

    @model_validator(mode="after")
    def _validate_consistency(self) -> PipelineSettings:
        if self.top_themes > self.max_themes:
            raise ValueError("top_themes cannot exceed max_themes")
        if self.target_draft_words > self.max_words:
            raise ValueError("target_draft_words cannot exceed max_words")
        return self


class LLMSettings(BaseModel):
    """LLM provider selection and rate-limit bounds without embedded credentials."""

    provider: str = Field(default="groq", min_length=1)
    model: str = Field(default="openai/gpt-oss-120b", min_length=1)
    temperature: float = Field(default=0.1, ge=0.0, le=1.0)
    rpm_limit: int = Field(default=30, ge=1)
    tpm_limit: int = Field(default=8000, ge=1000)


class DeliverySettings(BaseModel):
    """Google Docs and Gmail draft delivery preferences."""

    doc_title_prefix: str = Field(default="Groww Weekly Review Pulse", min_length=1)
    existing_doc_id: str | None = None
    recipient_alias: str = Field(min_length=3)


class AppSettings(BaseModel):
    """Root application configuration."""

    product: ProductSettings = Field(default_factory=ProductSettings)
    pipeline: PipelineSettings = Field(default_factory=PipelineSettings)
    llm: LLMSettings = Field(default_factory=LLMSettings)
    delivery: DeliverySettings


class DocsCreateToolConfig(BaseModel):
    """Tool/argument mapping for creating a Google Doc via MCP."""

    name: str = Field(min_length=1)
    title_arg: str = Field(min_length=1)
    content_arg: str | None = "content"
    extra_args: dict[str, Any] = Field(default_factory=dict)


class DocsUpdateToolConfig(BaseModel):
    """Tool/argument mapping for updating an existing Google Doc via MCP."""

    name: str = Field(min_length=1)
    doc_id_arg: str = Field(min_length=1)
    content_arg: str = Field(min_length=1)


class GoogleDocsToolsConfig(BaseModel):
    """Configured tool mappings for the Google Docs MCP server."""

    create_doc: DocsCreateToolConfig
    update_doc: DocsUpdateToolConfig | None = None

    @model_validator(mode="after")
    def _validate_two_step_content(self) -> GoogleDocsToolsConfig:
        if self.create_doc.content_arg is None and self.update_doc is None:
            raise ValueError(
                "google_docs.tools.update_doc is required when create_doc.content_arg is null"
            )
        return self


class GmailDraftToolConfig(BaseModel):
    """Tool/argument mapping for creating a Gmail draft via MCP (draft-only)."""

    name: str = Field(min_length=1)
    to_arg: str = Field(min_length=1)
    subject_arg: str = Field(min_length=1)
    body_arg: str = Field(min_length=1)


class GmailToolsConfig(BaseModel):
    """Configured tool mappings for the Gmail MCP server."""

    create_draft: GmailDraftToolConfig


class McpServerBaseConfig(BaseModel):
    """Transport settings for an external MCP server."""

    transport: Literal["stdio", "sse", "streamable_http"] = "stdio"
    command: str | None = None
    args: list[str] = Field(default_factory=list)
    env: dict[str, str] = Field(default_factory=dict)
    url: str | None = None
    headers: dict[str, str] = Field(default_factory=dict)

    @model_validator(mode="after")
    def _validate_transport_fields(self) -> McpServerBaseConfig:
        if self.transport == "stdio" and not self.command:
            raise ValueError("stdio MCP server requires 'command'")
        if self.transport in {"sse", "streamable_http"} and not self.url:
            raise ValueError(f"{self.transport} MCP server requires 'url'")
        return self


class GoogleDocsServerConfig(McpServerBaseConfig):
    """Google Docs MCP server configuration."""

    tools: GoogleDocsToolsConfig
    response_fields: dict[str, str] = Field(
        default_factory=lambda: {"doc_id": "documentId", "doc_url": "url"}
    )


class GmailServerConfig(McpServerBaseConfig):
    """Gmail MCP server configuration."""

    tools: GmailToolsConfig
    response_fields: dict[str, str] = Field(default_factory=lambda: {"draft_id": "id"})


class McpServersConfig(BaseModel):
    """Combined MCP configuration for Docs and Gmail servers."""

    google_docs: GoogleDocsServerConfig
    gmail: GmailServerConfig


def _load_json_object(path: Path, label: str) -> dict[str, Any]:
    """Read a JSON file and ensure its top-level value is an object."""
    raw: Any = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise TypeError(f"{label} file {path} must deserialize to a JSON object")
    return raw


def parse_dotenv(env_path: Path) -> dict[str, str]:
    """Parse key=value pairs from a .env file without modifying process state."""
    if not env_path.exists():
        return {}
    parsed: dict[str, str] = {}
    for raw_line in env_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in {"'", '"'}:
            value = value[1:-1]
        if key and value:
            parsed[key] = value
    return parsed


def load_dotenv(env_path: Path) -> dict[str, str]:
    """Load non-empty entries from .env into os.environ without clobbering existing vars."""
    parsed = parse_dotenv(env_path)
    for key, value in parsed.items():
        os.environ.setdefault(key, value)
    return parsed


def _apply_env_overrides(raw: dict[str, Any], env: Mapping[str, str]) -> dict[str, Any]:
    """Overlay required personal .env overrides onto a settings mapping."""
    alias = env.get("REVIEWLENS_RECIPIENT_ALIAS", "").strip()
    if alias:
        raw.setdefault("delivery", {})
        if isinstance(raw["delivery"], dict):
            raw["delivery"]["recipient_alias"] = alias
    existing_doc_id = env.get("REVIEWLENS_EXISTING_DOC_ID", "").strip()
    if existing_doc_id:
        raw.setdefault("delivery", {})
        if isinstance(raw["delivery"], dict):
            raw["delivery"]["existing_doc_id"] = existing_doc_id
    return raw


def load_settings(
    path: Path,
    env_path: Path | None = None,
    environ: Mapping[str, str] | None = None,
) -> AppSettings:
    """Load settings from JSON and apply optional .env and environment overrides."""
    raw = _load_json_object(path, "Settings")
    env_values: dict[str, str] = {}
    if env_path is not None:
        env_values.update(load_dotenv(env_path))
    source_env = environ if environ is not None else os.environ
    env_values.update({k: v for k, v in source_env.items() if v})
    _apply_env_overrides(raw, env_values)
    return AppSettings.model_validate(raw)


def load_mcp_config(path: Path) -> McpServersConfig:
    """Load and validate MCP server definitions from a JSON file."""
    raw = _load_json_object(path, "MCP config")
    return McpServersConfig.model_validate(raw)


def load_mcp_config_from_env(
    environ: Mapping[str, str] | None = None,
) -> McpServersConfig | None:
    """Build McpServersConfig from Render/cloud env vars when mcp_servers.json is absent."""
    env_map = environ if environ is not None else os.environ
    raw_json = env_map.get("REVIEWLENS_MCP_SERVERS_JSON", "").strip()
    if raw_json:
        parsed = json.loads(raw_json)
        if not isinstance(parsed, dict):
            raise TypeError("REVIEWLENS_MCP_SERVERS_JSON must deserialize to a JSON object")
        return McpServersConfig.model_validate(parsed)

    mcp_url = env_map.get("MCP_SERVER_URL", "").strip()
    if not mcp_url:
        return None

    headers: dict[str, str] = {}
    if env_map.get("MCP_AUTH_TOKEN", "").strip():
        headers["Authorization"] = "Bearer ${MCP_AUTH_TOKEN}"

    folder_id = env_map.get("GOOGLE_DRIVE_FOLDER_ID", "").strip()
    extra_args = {"folderId": folder_id} if folder_id else {}

    return McpServersConfig.model_validate(
        {
            "google_docs": {
                "transport": "streamable_http",
                "url": mcp_url,
                "headers": headers,
                "tools": {
                    "create_doc": {
                        "name": "reviewlens_document_create",
                        "title_arg": "title",
                        "content_arg": None,
                        "extra_args": extra_args,
                    },
                    "update_doc": {
                        "name": "reviewlens_document_update",
                        "doc_id_arg": "documentId",
                        "content_arg": "content",
                    },
                },
                "response_fields": {
                    "doc_id": "documentId",
                    "doc_url": "documentUrl",
                },
            },
            "gmail": {
                "transport": "streamable_http",
                "url": mcp_url,
                "headers": headers,
                "tools": {
                    "create_draft": {
                        "name": "reviewlens_draft_create",
                        "to_arg": "to",
                        "subject_arg": "subject",
                        "body_arg": "body",
                    }
                },
                "response_fields": {"draft_id": "draftId"},
            },
        }
    )

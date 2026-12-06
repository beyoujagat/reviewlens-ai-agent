"""MCP client adapters for Google Docs and Gmail (draft-only) servers."""

from __future__ import annotations

import asyncio
import json
import os
import re
from collections.abc import Awaitable, Callable, Mapping
from contextlib import asynccontextmanager
from typing import Any

from mcp import ClientSession, StdioServerParameters
from mcp.client.sse import sse_client
from mcp.client.stdio import stdio_client
from mcp.client.streamable_http import create_mcp_http_client, streamable_http_client

from src.config import GmailServerConfig, GoogleDocsServerConfig, McpServerBaseConfig
from src.deliver.ports import DeliveryError

_GOOGLE_DOC_URL_RE = re.compile(
    r"https://docs\.google\.com/document/d/([A-Za-z0-9_-]+)(?:[^\s)\"'>]*)"
)
_DRAFT_ID_TEXT_RE = re.compile(r"(?:draft[_\s-]*id|id)\s*[:=]\s*([A-Za-z0-9_-]+)", re.IGNORECASE)
_FORBIDDEN_SEND_TOOL_RE = re.compile(r"(?:^|[_-])send(?:$|[_-])", re.IGNORECASE)
_ENV_VAR_RE = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}")

McpToolCaller = Callable[[str, dict[str, Any]], Any | Awaitable[Any]]


def _run_async(coro: Awaitable[Any]) -> Any:
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(coro)
    raise DeliveryError(
        "Synchronous MCP adapter cannot run inside an active asyncio event loop."
    )


def resolve_env_placeholders(
    mapping: Mapping[str, str],
    server_name: str,
    *,
    environ: Mapping[str, str] | None = None,
) -> dict[str, str]:
    """Expand ``${VAR_NAME}`` placeholders from environment variables."""
    env_source = environ if environ is not None else os.environ
    resolved: dict[str, str] = {}
    for key, value in mapping.items():

        def _replace(match: re.Match[str]) -> str:
            var_name = match.group(1)
            env_val = env_source.get(var_name, "").strip()
            if not env_val:
                raise DeliveryError(
                    f"[{server_name}] Missing environment variable '{var_name}' required by "
                    f"mcp_servers.json. Add {var_name}=<value> to your .env file.",
                    server_name=server_name,
                )
            return env_val

        resolved[key] = _ENV_VAR_RE.sub(_replace, value)
    return resolved


@asynccontextmanager
async def _open_mcp_session(config: McpServerBaseConfig, server_name: str):
    if config.transport == "stdio":
        if not config.command:
            raise DeliveryError(
                f"[{server_name}] stdio transport requires 'command' in mcp_servers config.",
                server_name=server_name,
            )
        expanded_env = resolve_env_placeholders(config.env, server_name) if config.env else {}
        merged_env = {**os.environ, **expanded_env} if expanded_env else None
        params = StdioServerParameters(
            command=config.command,
            args=list(config.args),
            env=merged_env,
        )
        async with (
            stdio_client(params) as (read_stream, write_stream),
            ClientSession(read_stream, write_stream) as session,
        ):
            await session.initialize()
            yield session
        return

    if config.transport == "sse":
        if not config.url:
            raise DeliveryError(
                f"[{server_name}] sse transport requires 'url' in mcp_servers config.",
                server_name=server_name,
            )
        resolved_headers = (
            resolve_env_placeholders(config.headers, server_name) if config.headers else None
        )
        async with (
            sse_client(config.url, headers=resolved_headers) as (
                read_stream,
                write_stream,
            ),
            ClientSession(read_stream, write_stream) as session,
        ):
            await session.initialize()
            yield session
        return

    if config.transport == "streamable_http":
        if not config.url:
            raise DeliveryError(
                f"[{server_name}] streamable_http transport requires 'url' in mcp_servers config.",
                server_name=server_name,
            )
        resolved_headers = (
            resolve_env_placeholders(config.headers, server_name) if config.headers else None
        )
        async with (
            create_mcp_http_client(headers=resolved_headers) as http_client,
            streamable_http_client(config.url, http_client=http_client) as (
                read_stream,
                write_stream,
            ),
            ClientSession(read_stream, write_stream) as session,
        ):
            await session.initialize()
            yield session
        return

    raise DeliveryError(
        f"[{server_name}] Unsupported MCP transport '{config.transport}'.",
        server_name=server_name,
    )


async def _invoke_mcp_tool(
    config: McpServerBaseConfig,
    server_name: str,
    tool_name: str,
    arguments: dict[str, Any],
) -> Any:
    try:
        async with _open_mcp_session(config, server_name) as session:
            return await session.call_tool(tool_name, arguments=arguments)
    except DeliveryError:
        raise
    except Exception as exc:
        raise DeliveryError(
            f"[{server_name}] MCP call to tool '{tool_name}' failed ({exc}). "
            f"Verify '{server_name}' server connectivity and authentication in mcp_servers.json.",
            server_name=server_name,
        ) from exc


def _raise_if_tool_error(
    payload: dict[str, Any],
    combined_text: str,
    server_name: str,
    tool_name: str,
) -> None:
    if payload.get("success") is False or (
        payload.get("error") and not payload.get("documentId") and not payload.get("draftId")
    ):
        err_code = payload.get("error") or "MCP_TOOL_FAILED"
        err_msg = payload.get("message") or combined_text or str(err_code)
        raise DeliveryError(
            f"[{server_name}] MCP tool '{tool_name}' returned error {err_code}: {err_msg}",
            server_name=server_name,
        )


def _extract_payload_and_text(
    raw_result: Any, server_name: str, tool_name: str
) -> tuple[dict[str, Any], str]:
    """Normalize MCP CallToolResult, dict, or string into ``(json_dict, raw_text)``."""
    if isinstance(raw_result, dict):
        combined = json.dumps(raw_result, ensure_ascii=False)
        _raise_if_tool_error(raw_result, combined, server_name, tool_name)
        return raw_result, combined
    if isinstance(raw_result, str):
        stripped = raw_result.strip()
        try:
            parsed = json.loads(stripped)
            if isinstance(parsed, dict):
                _raise_if_tool_error(parsed, stripped, server_name, tool_name)
                return parsed, stripped
        except json.JSONDecodeError:
            pass
        return {}, stripped

    is_error = getattr(raw_result, "isError", False)
    text_chunks: list[str] = []
    structured = getattr(raw_result, "structuredContent", None)
    payload: dict[str, Any] = dict(structured) if isinstance(structured, dict) else {}

    content_items = getattr(raw_result, "content", None) or []
    for item in content_items:
        item_text = getattr(item, "text", None)
        if item_text is None and isinstance(item, dict):
            item_text = item.get("text")
        if isinstance(item_text, str) and item_text.strip():
            text_chunks.append(item_text.strip())

    combined_text = "\n".join(text_chunks).strip()
    if is_error:
        detail = combined_text or "MCP tool returned isError=True"
        raise DeliveryError(
            f"[{server_name}] MCP tool '{tool_name}' failed: {detail}. "
            f"Check '{server_name}' authentication or permissions.",
            server_name=server_name,
        )

    if not payload and combined_text:
        try:
            parsed = json.loads(combined_text)
            if isinstance(parsed, dict):
                payload = parsed
        except json.JSONDecodeError:
            pass

    _raise_if_tool_error(payload, combined_text, server_name, tool_name)
    return payload, combined_text


def _lookup_first_str(payload: dict[str, Any], keys: tuple[str, ...]) -> str | None:
    for key in keys:
        value = payload.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return None


def _dispatch_tool_call(
    *,
    config: McpServerBaseConfig,
    server_name: str,
    tool_name: str,
    arguments: dict[str, Any],
    tool_caller: McpToolCaller | None,
) -> Any:
    if tool_caller is not None:
        try:
            result = tool_caller(tool_name, arguments)
            if asyncio.iscoroutine(result):
                return _run_async(result)
            return result
        except DeliveryError:
            raise
        except Exception as exc:
            raise DeliveryError(
                f"[{server_name}] MCP call to '{tool_name}' failed: {exc}",
                server_name=server_name,
            ) from exc
    return _run_async(_invoke_mcp_tool(config, server_name, tool_name, arguments))


class McpDocsAdapter:
    """DocsPort implementation backed by a configured Google Docs MCP server."""

    SERVER_NAME = "google_docs"

    def __init__(
        self,
        config: GoogleDocsServerConfig,
        *,
        tool_caller: McpToolCaller | None = None,
    ) -> None:
        self.config = config
        self._tool_caller = tool_caller

    def _extract_doc_ref(
        self, raw: Any, tool_name: str
    ) -> tuple[str | None, str | None]:
        payload, text = _extract_payload_and_text(raw, self.SERVER_NAME, tool_name)
        doc_id_key = self.config.response_fields.get("doc_id", "documentId")
        doc_url_key = self.config.response_fields.get("doc_url", "url")

        doc_id = _lookup_first_str(payload, (doc_id_key, "documentId", "doc_id", "id"))
        doc_url = _lookup_first_str(
            payload, (doc_url_key, "documentUrl", "url", "doc_url", "webViewLink")
        )

        if (not doc_url or not doc_id) and text:
            url_match = _GOOGLE_DOC_URL_RE.search(text)
            if url_match:
                doc_url = doc_url or url_match.group(0)
                doc_id = doc_id or url_match.group(1)

        return doc_id, doc_url

    def publish_pulse(
        self,
        title: str,
        content: str,
        existing_doc_id: str | None = None,
    ) -> tuple[str, str]:
        if existing_doc_id and self.config.tools.update_doc is not None:
            update_cfg = self.config.tools.update_doc
            raw = _dispatch_tool_call(
                config=self.config,
                server_name=self.SERVER_NAME,
                tool_name=update_cfg.name,
                arguments={
                    update_cfg.doc_id_arg: existing_doc_id,
                    update_cfg.content_arg: content,
                },
                tool_caller=self._tool_caller,
            )
            doc_id, doc_url = self._extract_doc_ref(raw, update_cfg.name)
            final_id = doc_id or existing_doc_id
            final_url = doc_url or f"https://docs.google.com/document/d/{final_id}/edit"
            return final_id, final_url

        create_cfg = self.config.tools.create_doc
        create_args: dict[str, Any] = {
            **create_cfg.extra_args,
            create_cfg.title_arg: title,
        }
        if create_cfg.content_arg is not None:
            create_args[create_cfg.content_arg] = content

        raw_create = _dispatch_tool_call(
            config=self.config,
            server_name=self.SERVER_NAME,
            tool_name=create_cfg.name,
            arguments=create_args,
            tool_caller=self._tool_caller,
        )
        doc_id, doc_url = self._extract_doc_ref(raw_create, create_cfg.name)

        if create_cfg.content_arg is None:
            update_cfg = self.config.tools.update_doc
            if update_cfg is None or not doc_id:
                raise DeliveryError(
                    f"[{self.SERVER_NAME}] Two-step creation requires documentId from "
                    f"'{create_cfg.name}' and configured 'update_doc'.",
                    server_name=self.SERVER_NAME,
                )
            raw_update = _dispatch_tool_call(
                config=self.config,
                server_name=self.SERVER_NAME,
                tool_name=update_cfg.name,
                arguments={
                    update_cfg.doc_id_arg: doc_id,
                    update_cfg.content_arg: content,
                },
                tool_caller=self._tool_caller,
            )
            upd_id, upd_url = self._extract_doc_ref(raw_update, update_cfg.name)
            doc_id = upd_id or doc_id
            doc_url = upd_url or doc_url

        if doc_id and not doc_url:
            doc_url = f"https://docs.google.com/document/d/{doc_id}/edit"

        if not doc_id and not doc_url:
            raise DeliveryError(
                f"[{self.SERVER_NAME}] Tool '{create_cfg.name}' returned neither doc_id nor doc_url.",
                server_name=self.SERVER_NAME,
            )
        return doc_id or "", doc_url or ""


class McpGmailAdapter:
    """Draft-only GmailPort implementation backed by a configured Gmail MCP server."""

    SERVER_NAME = "gmail"

    def __init__(
        self,
        config: GmailServerConfig,
        *,
        tool_caller: McpToolCaller | None = None,
    ) -> None:
        self.config = config
        self._tool_caller = tool_caller
        tool_name = config.tools.create_draft.name
        if _FORBIDDEN_SEND_TOOL_RE.search(tool_name):
            raise DeliveryError(
                f"[{self.SERVER_NAME}] Refusing send-capable tool '{tool_name}'; "
                "only draft creation is permitted.",
                server_name=self.SERVER_NAME,
            )

    def create_draft(self, to: str, subject: str, body: str) -> str:
        tool_cfg = self.config.tools.create_draft
        arguments = {
            tool_cfg.to_arg: to,
            tool_cfg.subject_arg: subject,
            tool_cfg.body_arg: body,
        }
        raw = _dispatch_tool_call(
            config=self.config,
            server_name=self.SERVER_NAME,
            tool_name=tool_cfg.name,
            arguments=arguments,
            tool_caller=self._tool_caller,
        )
        payload, text = _extract_payload_and_text(raw, self.SERVER_NAME, tool_cfg.name)

        draft_id_key = self.config.response_fields.get("draft_id", "id")
        draft_id = _lookup_first_str(payload, (draft_id_key, "draftId", "draft_id", "id"))

        if not draft_id and text:
            id_match = _DRAFT_ID_TEXT_RE.search(text)
            if id_match:
                draft_id = id_match.group(1)

        if not draft_id:
            raise DeliveryError(
                f"[{self.SERVER_NAME}] Tool '{tool_cfg.name}' response did not contain a draft_id.",
                server_name=self.SERVER_NAME,
            )
        return draft_id

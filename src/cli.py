"""Command-line orchestrator for the ReviewLens AI Agent pipeline."""

from __future__ import annotations

import argparse
import datetime as dt
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import TextIO

from src.analyze import LLMClient, analyze_from_raw, build_llm_client
from src.config import AppSettings, PipelineSettings, load_mcp_config, load_settings
from src.deliver import (
    DocsPort,
    GmailPort,
    McpDocsAdapter,
    McpGmailAdapter,
    deliver_pulse,
    generate_run_id,
    load_run_pulse,
)
from src.ingest import (
    fetch_app_store_rss,
    fetch_play_store_public,
    load_from_paths,
    save_public_snapshot,
)
from src.models import DeliveryReceipt, SanitizedReview, VerifiedPulse

DEFAULT_SETTINGS_PATH = Path("config/settings.json")
FALLBACK_SETTINGS_PATH = Path("config/settings.example.json")
DEFAULT_MCP_CONFIG_PATH = Path("config/mcp_servers.json")
DEFAULT_ENV_PATH = Path(".env")
DEFAULT_ARTIFACTS_DIR = Path("artifacts")


def build_parser() -> argparse.ArgumentParser:
    """Create the ReviewLens CLI argument parser."""
    parser = argparse.ArgumentParser(
        prog="python -m src.cli",
        description="Generate and deliver a verified <=250-word Groww weekly review pulse.",
    )
    parser.add_argument(
        "--from-export",
        dest="export_paths",
        action="append",
        type=Path,
        default=[],
        help="Path to a local public review export (.json or .csv). Repeatable.",
    )
    parser.add_argument(
        "--fetch-public",
        action="store_true",
        help="Fetch unauthenticated public App Store RSS and Play Store reviews.",
    )
    parser.add_argument(
        "--allow-partial",
        action="store_true",
        help="Allow partial public feed results if rate-limited mid-pagination.",
    )
    parser.add_argument(
        "--play-pages",
        type=int,
        default=3,
        help="Maximum Play Store review pages (100 reviews/page) for --fetch-public (default: 3).",
    )
    parser.add_argument(
        "--app-pages",
        type=int,
        default=5,
        help="Maximum App Store RSS pages (up to 50 reviews/page) for --fetch-public (default: 5).",
    )
    parser.add_argument(
        "--window-weeks",
        type=int,
        default=None,
        help="Rolling review window size in weeks (8..12). Overrides config.",
    )
    parser.add_argument(
        "--run-date",
        type=dt.date.fromisoformat,
        default=None,
        help="Anchor run date (YYYY-MM-DD). Defaults to today.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Run Stages 1-4, save artifacts, and print pulse without calling MCP servers.",
    )
    parser.add_argument(
        "--deliver-only",
        dest="deliver_only_run_id",
        type=str,
        default=None,
        help="Skip Stages 1-4 and deliver an existing run from artifacts/runs/<run_id>/.",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="Force live delivery even if a delivered receipt already exists for this window.",
    )
    parser.add_argument(
        "--config",
        dest="config_path",
        type=Path,
        default=None,
        help="Path to settings JSON (defaults to config/settings.json or settings.example.json).",
    )
    parser.add_argument(
        "--mcp-config",
        dest="mcp_config_path",
        type=Path,
        default=None,
        help="Path to MCP servers JSON (defaults to config/mcp_servers.json).",
    )
    parser.add_argument(
        "--env-file",
        dest="env_path",
        type=Path,
        default=DEFAULT_ENV_PATH,
        help="Optional .env file path (defaults to .env).",
    )
    parser.add_argument(
        "--artifacts-dir",
        type=Path,
        default=DEFAULT_ARTIFACTS_DIR,
        help="Root directory for cached snapshots and run artifacts (defaults to artifacts/).",
    )
    return parser


def _resolve_settings_path(explicit_path: Path | None) -> Path:
    if explicit_path is not None:
        if not explicit_path.exists():
            raise FileNotFoundError(f"Settings file not found: {explicit_path}")
        return explicit_path
    if DEFAULT_SETTINGS_PATH.exists():
        return DEFAULT_SETTINGS_PATH
    if FALLBACK_SETTINGS_PATH.exists():
        return FALLBACK_SETTINGS_PATH
    raise FileNotFoundError(
        f"Neither {DEFAULT_SETTINGS_PATH} nor {FALLBACK_SETTINGS_PATH} exists."
    )


def _resolve_mcp_ports(
    mcp_config_path: Path | None,
    docs_port: DocsPort | None,
    gmail_port: GmailPort | None,
) -> tuple[DocsPort, GmailPort]:
    if docs_port is not None and gmail_port is not None:
        return docs_port, gmail_port

    cfg_path = mcp_config_path or DEFAULT_MCP_CONFIG_PATH
    if not cfg_path.exists():
        raise FileNotFoundError(
            f"MCP config not found at {cfg_path}. Copy config/mcp_servers.example.json "
            f"to {DEFAULT_MCP_CONFIG_PATH} or pass --mcp-config."
        )
    mcp_cfg = load_mcp_config(cfg_path)
    return (
        docs_port or McpDocsAdapter(mcp_cfg.google_docs),
        gmail_port or McpGmailAdapter(mcp_cfg.gmail),
    )


def _parse_play_lang_country(settings: AppSettings) -> tuple[str, str]:
    hl = settings.product.play_store_hl
    if "_" in hl:
        lang, country = hl.split("_", 1)
        return lang.lower(), country.lower()
    return hl.lower(), settings.product.app_store_country.lower()


def _ingest_reviews(
    args: argparse.Namespace,
    settings: AppSettings,
    run_date: dt.date,
    window_weeks: int,
) -> list[SanitizedReview]:
    collected: list[SanitizedReview] = []
    if args.export_paths:
        loaded, _ = load_from_paths(args.export_paths, default_store="play_store")
        collected.extend(loaded)

    if args.fetch_public:
        cutoff = run_date - dt.timedelta(weeks=window_weeks)
        app_reviews, _ = fetch_app_store_rss(
            app_id=settings.product.app_store_id,
            country=settings.product.app_store_country,
            cutoff_date=cutoff,
            max_pages=args.app_pages,
            allow_partial=args.allow_partial,
        )
        lang, country = _parse_play_lang_country(settings)
        play_reviews, _ = fetch_play_store_public(
            package_id=settings.product.play_store_id,
            lang=lang,
            country=country,
            cutoff_date=cutoff,
            max_pages=args.play_pages,
            allow_partial=args.allow_partial,
        )
        public_reviews = [*app_reviews, *play_reviews]
        save_public_snapshot(public_reviews, args.artifacts_dir / "cache", run_date)
        collected.extend(public_reviews)

    return collected


def _print_summary(
    pulse: VerifiedPulse,
    receipt: DeliveryReceipt,
    run_dir: Path,
    stream: TextIO,
) -> None:
    stream.write(f"{pulse.rendered_note}\n\n")
    stream.write("---\n")
    stream.write(f"Run ID: {receipt.run_id}\n")
    stream.write(f"Status: {receipt.status} (dry_run={receipt.dry_run})\n")
    stream.write(
        f"Verification: PASSED | Words: {pulse.word_count}/250 | "
        f"Themes: {len(pulse.all_themes)} (Top {len(pulse.top_themes)}) | "
        f"Quotes: {len(pulse.quotes)}/3\n"
    )
    if receipt.doc_url:
        stream.write(f"Google Doc: {receipt.doc_url}\n")
    if receipt.gmail_draft_id:
        stream.write(f"Gmail Draft ID: {receipt.gmail_draft_id}\n")
    stream.write(f"Artifacts: {run_dir}\n")


def run_cli(
    argv: Sequence[str] | None = None,
    *,
    llm_client: LLMClient | None = None,
    docs_port: DocsPort | None = None,
    gmail_port: GmailPort | None = None,
    stdout: TextIO | None = None,
) -> DeliveryReceipt:
    """Execute the end-to-end CLI pipeline and return the resulting DeliveryReceipt."""
    parser = build_parser()
    args = parser.parse_args(list(argv) if argv is not None else None)
    out = stdout or sys.stdout

    settings_path = _resolve_settings_path(args.config_path)
    env_path = args.env_path if args.env_path and args.env_path.exists() else None
    settings = load_settings(settings_path, env_path=env_path)

    if args.window_weeks is not None:
        validated_pipeline = PipelineSettings.model_validate(
            {**settings.pipeline.model_dump(), "window_weeks": args.window_weeks}
        )
        settings = settings.model_copy(update={"pipeline": validated_pipeline})

    if args.deliver_only_run_id:
        if args.dry_run:
            raise ValueError("--deliver-only cannot be combined with --dry-run.")
        if args.export_paths or args.fetch_public:
            raise ValueError("--deliver-only cannot be combined with --from-export or --fetch-public.")
        run_id = args.deliver_only_run_id
        run_dir = args.artifacts_dir / "runs" / run_id
        pulse = load_run_pulse(run_dir)
    else:
        if not args.export_paths and not args.fetch_public:
            raise ValueError(
                "Provide at least one input source (--from-export or --fetch-public), "
                "or pass --deliver-only <run_id>."
            )
        run_date = args.run_date or dt.date.today()
        raw_reviews = _ingest_reviews(args, settings, run_date, settings.pipeline.window_weeks)
        active_llm = llm_client or build_llm_client(settings.llm)
        pulse, _ = analyze_from_raw(
            raw_reviews,
            active_llm,
            settings,
            run_date=run_date,
            window_weeks=settings.pipeline.window_weeks,
        )
        run_id = generate_run_id(pulse)
        run_dir = args.artifacts_dir / "runs" / run_id

    active_docs: DocsPort | None = None
    active_gmail: GmailPort | None = None
    if not args.dry_run:
        active_docs, active_gmail = _resolve_mcp_ports(
            args.mcp_config_path, docs_port, gmail_port
        )

    receipt = deliver_pulse(
        pulse,
        run_id=run_id,
        artifacts_dir=args.artifacts_dir,
        settings=settings,
        docs_port=active_docs,
        gmail_port=active_gmail,
        dry_run=args.dry_run,
        force=args.force,
    )
    _print_summary(pulse, receipt, run_dir, out)
    return receipt


def main(argv: Sequence[str] | None = None) -> int:
    """CLI entrypoint returning POSIX exit code."""
    try:
        run_cli(argv)
        return 0
    except (ValueError, OSError, RuntimeError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())

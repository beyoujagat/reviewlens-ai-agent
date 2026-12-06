"""FastAPI web backend for ReviewLens AI Agent (Render-ready)."""

from src.api.app import app, create_app
from src.api.service import ApiRuntime

__all__ = ["ApiRuntime", "app", "create_app"]

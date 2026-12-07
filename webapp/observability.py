"""Optional Langfuse instrumentation shared by agents and their tools."""
from __future__ import annotations

import logging
import os
from typing import Any

logger = logging.getLogger(__name__)

try:
    if not os.getenv("LANGFUSE_PUBLIC_KEY"):
        raise ImportError("Langfuse is not configured")
    from langfuse import observe
except ImportError:
    def observe(**_kwargs):
        def decorator(function):
            return function
        return decorator


def update_generation(**fields: Any) -> None:
    if not os.getenv("LANGFUSE_PUBLIC_KEY"):
        return
    try:
        from langfuse import get_client
        get_client().update_current_generation(**fields)
    except Exception:
        # A telemetry outage must not prevent a department from answering.
        logger.warning("Langfuse generation update skipped", exc_info=True)

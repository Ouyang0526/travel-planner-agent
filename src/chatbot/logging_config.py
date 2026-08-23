"""Central logging configuration for the backend graphs."""

from __future__ import annotations

import logging
import os
import re
import sys

LOGGER_NAME = "travel_agent"
DEFAULT_LOG_LEVEL = logging.WARNING
_SENSITIVE_VALUE = re.compile(
    r"(?i)(api[_-]?key|access[_-]?token|token|secret|password)"
    r"(\s*[:=]\s*|\s+)([^\s,;&]+)"
)
_BEARER_VALUE = re.compile(r"(?i)(bearer\s+)[^\s,;&]+")


def configure_logging() -> None:
    """Configure one stderr handler with WARNING as the default threshold."""
    logger = logging.getLogger(LOGGER_NAME)
    if logger.handlers:
        return
    level_name = os.environ.get("TRAVEL_AGENT_LOG_LEVEL", "WARNING").upper()
    level = getattr(logging, level_name, DEFAULT_LOG_LEVEL)
    handler = logging.StreamHandler(sys.stderr)
    handler.setFormatter(
        logging.Formatter(
            "%(asctime)s | %(levelname)s | %(name)s | %(message)s",
            datefmt="%Y-%m-%d %H:%M:%S",
        )
    )
    logger.setLevel(level)
    logger.addHandler(handler)
    logger.propagate = False


def safe_exception_message(exc: BaseException) -> str:
    """Return a short exception reason with credential-like values removed."""
    message = str(exc).replace("\r", " ").replace("\n", " ").strip()
    message = _SENSITIVE_VALUE.sub(r"\1=<redacted>", message)
    message = _BEARER_VALUE.sub(r"\1<redacted>", message)
    return f"{type(exc).__name__}: {message[:240]}"

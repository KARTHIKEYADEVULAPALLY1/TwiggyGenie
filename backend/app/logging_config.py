"""Structured JSON logging configuration without secret leakage."""

import json
import logging
import sys
from datetime import UTC, datetime
from typing import Any

from app.genie.redaction import SecretRedactingFilter


class JsonFormatter(logging.Formatter):
    """Emit structured single-line JSON log records."""

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "timestamp": datetime.now(UTC).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }
        if record.exc_info:
            payload["exception"] = self.formatException(record.exc_info)
        return json.dumps(payload, ensure_ascii=False)


def configure_logging(level: str = "INFO") -> None:
    """Configure root logger with structured JSON formatting."""
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JsonFormatter())
    handler.addFilter(SecretRedactingFilter())

    root_logger = logging.getLogger()
    root_logger.handlers.clear()
    root_logger.addHandler(handler)
    root_logger.setLevel(level.upper())

    for noisy_logger in ("uvicorn.access",):
        logging.getLogger(noisy_logger).setLevel(level.upper())

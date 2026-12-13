"""Structured JSON logging ensuring every simulator log entry carries simulated=True."""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any


class SimulatedJsonFormatter(logging.Formatter):
    """Format log records as JSON with `"simulated": true` always included."""

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "simulated": True,
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }
        extra_fields = getattr(record, "sim_fields", None)
        if isinstance(extra_fields, dict):
            for key, value in extra_fields.items():
                if key != "simulated":
                    payload[key] = value
        return json.dumps(payload, sort_keys=True, separators=(",", ":"))


def configure_simulator_logger(
    *,
    log_file: Path | None = None,
    level: int = logging.INFO,
) -> logging.Logger:
    """Create or reconfigure the simulator logger with `"simulated": true` JSON output."""
    logger = logging.getLogger("motorguard.simulator")
    logger.setLevel(level)
    logger.propagate = False

    for handler in list(logger.handlers):
        handler.close()
        logger.removeHandler(handler)

    formatter = SimulatedJsonFormatter()

    stream_handler = logging.StreamHandler()
    stream_handler.setFormatter(formatter)
    logger.addHandler(stream_handler)

    if log_file is not None:
        log_file.parent.mkdir(parents=True, exist_ok=True)
        file_handler = logging.FileHandler(log_file, mode="w", encoding="utf-8")
        file_handler.setFormatter(formatter)
        logger.addHandler(file_handler)

    return logger

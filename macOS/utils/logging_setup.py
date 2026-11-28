"""Midnight-rotating file logging setup for VoiceMint lifecycle, warnings, and errors."""

import logging
from logging.handlers import TimedRotatingFileHandler
from pathlib import Path


def configure_logging(
    log_file: Path,
    *,
    log_keep_days: int,
    logger_name: str,
    log_format: str,
) -> logging.Logger:
    """Ensure `log_file.parent` exists and attach a midnight-rotating file handler."""
    log_file.parent.mkdir(parents=True, exist_ok=True)
    logger = logging.getLogger(logger_name)
    logger.setLevel(logging.INFO)
    logger.propagate = False

    for existing in list(logger.handlers):
        if isinstance(existing, TimedRotatingFileHandler):
            logger.removeHandler(existing)
            existing.close()

    handler = TimedRotatingFileHandler(
        filename=str(log_file),
        when="midnight",
        interval=1,
        backupCount=max(0, log_keep_days),
        encoding="utf-8",
    )
    handler.setLevel(logging.INFO)
    handler.setFormatter(logging.Formatter(log_format))
    logger.addHandler(handler)
    return logger

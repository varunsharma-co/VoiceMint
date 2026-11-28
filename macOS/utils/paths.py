"""Centralized storage and log path resolution for the macOS app."""

from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class AppPaths:
    """Immutable locations for configuration, history, and rotating logs."""

    app_dir: Path
    data_dir: Path
    logs_dir: Path
    config_file: Path
    history_file: Path
    log_file: Path


def resolve_app_paths(
    app_dir: Path,
    *,
    log_dir_name: str,
    log_file_name: str,
    config_file_name: str,
    history_file_name: str,
) -> AppPaths:
    """Resolve workspace paths now, structured for single-place Library migration later."""
    root = app_dir.resolve()
    # Terminal runs store writable state and logs inside `app_dir`; future `.app`
    # bundling can redirect `data_dir` and `logs_dir` to ~/Library here alone.
    data_dir = root
    logs_dir = root / log_dir_name
    return AppPaths(
        app_dir=root,
        data_dir=data_dir,
        logs_dir=logs_dir,
        config_file=data_dir / config_file_name,
        history_file=data_dir / history_file_name,
        log_file=logs_dir / log_file_name,
    )

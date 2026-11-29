"""Settings data contracts, field metadata, and ConfigStore validation helpers."""

import logging
import math
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Protocol

from pydantic import ValidationError

from utils import one_line


class RuntimeConfigSnapshot(Protocol):
    """Minimal immutable settings view consumed by `AppController` and Settings."""

    @property
    def active_stt_provider(self) -> str:
        """Configured active STT provider identifier."""

    @property
    def active_injection_method(self) -> str:
        """Configured active text injection method identifier."""

    @property
    def silence_timeout_seconds(self) -> float:
        """Configured inactivity timeout in seconds."""

    @property
    def max_history_messages(self) -> int:
        """Configured maximum number of retained session history entries."""

    @property
    def history_save_interval_minutes(self) -> float:
        """Configured periodic background history flush interval in minutes."""

    @property
    def ideal_flush_word_count(self) -> int:
        """Configured ideal word threshold before clipboard flush."""

    @property
    def failsafe_flush_multiplier(self) -> float:
        """Configured failsafe multiplier for clipboard flush."""

    @property
    def clipboard_restore_delay_sec(self) -> float:
        """Configured delay before restoring the prior pasteboard."""


class ConfigStorePort(Protocol):
    """Port for reading, reloading, and updating validated configuration snapshots."""

    @property
    def current(self) -> RuntimeConfigSnapshot:
        """Return the active immutable configuration snapshot."""

    def reload(self) -> bool:
        """Reload configuration from disk, retaining last valid settings on error."""

    def update(self, **changes: object) -> RuntimeConfigSnapshot:
        """Validate partial changes, persist atomically, and swap the active snapshot."""


@dataclass(frozen=True)
class SettingsValues:
    """Display-ready snapshot of configurable settings for the Settings window."""

    stt_provider: str
    injection_method: str
    silence_timeout_seconds: float
    max_history_messages: int
    history_save_interval_minutes: float
    ideal_flush_word_count: int
    failsafe_flush_multiplier: float
    clipboard_restore_delay_sec: float


@dataclass(frozen=True)
class SettingsFormInput:
    """Raw string values captured from editable Settings window fields."""

    silence_timeout_seconds: str
    max_history_messages: str
    history_save_interval_minutes: str
    ideal_flush_word_count: str
    failsafe_flush_multiplier: str
    clipboard_restore_delay_sec: str


@dataclass(frozen=True)
class SettingsSaveResult:
    """Outcome of validating and persisting Settings edits via `ConfigStore`."""

    ok: bool
    error_message: str | None = None
    field_errors: dict[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class SettingsFieldSpec:
    """Metadata linking a `PersistedConfig` key to its UI label, tab, and parser."""

    key: str
    label: str
    tab_id: str
    parser: Callable[[str], int | float]


def _parse_strict_int(raw: str, label: str) -> int:
    cleaned = raw.strip()
    if not cleaned or "_" in cleaned:
        raise ValueError(f"{label} must be a whole number.")
    try:
        return int(cleaned)
    except ValueError as exc:
        raise ValueError(f"{label} must be a whole number.") from exc


def _parse_finite_float(raw: str, label: str) -> float:
    cleaned = raw.strip()
    if not cleaned or "_" in cleaned:
        raise ValueError(f"{label} must be a valid number.")
    try:
        value = float(cleaned)
    except ValueError as exc:
        raise ValueError(f"{label} must be a valid number.") from exc
    if not math.isfinite(value):
        raise ValueError(f"{label} must be a finite number.")
    return value


SETTINGS_FIELDS: tuple[SettingsFieldSpec, ...] = (
    SettingsFieldSpec(
        key="silence_timeout_seconds",
        label="Silence Timeout (sec)",
        tab_id="application",
        parser=lambda raw: _parse_finite_float(raw, "Silence Timeout (sec)"),
    ),
    SettingsFieldSpec(
        key="max_history_messages",
        label="Max History Messages",
        tab_id="history",
        parser=lambda raw: _parse_strict_int(raw, "Max History Messages"),
    ),
    SettingsFieldSpec(
        key="history_save_interval_minutes",
        label="History Save Interval (min)",
        tab_id="history",
        parser=lambda raw: _parse_finite_float(raw, "History Save Interval (min)"),
    ),
    SettingsFieldSpec(
        key="ideal_flush_word_count",
        label="Ideal Flush Word Count",
        tab_id="clipboard_injection",
        parser=lambda raw: _parse_strict_int(raw, "Ideal Flush Word Count"),
    ),
    SettingsFieldSpec(
        key="failsafe_flush_multiplier",
        label="Failsafe Flush Multiplier",
        tab_id="clipboard_injection",
        parser=lambda raw: _parse_finite_float(raw, "Failsafe Flush Multiplier"),
    ),
    SettingsFieldSpec(
        key="clipboard_restore_delay_sec",
        label="Clipboard Restore Delay (sec)",
        tab_id="clipboard_injection",
        parser=lambda raw: _parse_finite_float(raw, "Clipboard Restore Delay (sec)"),
    ),
)

_FIELD_BY_KEY: dict[str, SettingsFieldSpec] = {spec.key: spec for spec in SETTINGS_FIELDS}

_PROVIDER_DISPLAY_NAMES: dict[str, str] = {
    "soniox": "Soniox",
    "clipboard": "Clipboard",
}


def snapshot_to_settings_values(snapshot: RuntimeConfigSnapshot) -> SettingsValues:
    """Convert a `RuntimeConfigSnapshot` into display-ready `SettingsValues`."""
    return SettingsValues(
        stt_provider=_PROVIDER_DISPLAY_NAMES.get(
            snapshot.active_stt_provider.lower(), snapshot.active_stt_provider.title()
        ),
        injection_method=_PROVIDER_DISPLAY_NAMES.get(
            snapshot.active_injection_method.lower(),
            snapshot.active_injection_method.title(),
        ),
        silence_timeout_seconds=snapshot.silence_timeout_seconds,
        max_history_messages=snapshot.max_history_messages,
        history_save_interval_minutes=snapshot.history_save_interval_minutes,
        ideal_flush_word_count=snapshot.ideal_flush_word_count,
        failsafe_flush_multiplier=snapshot.failsafe_flush_multiplier,
        clipboard_restore_delay_sec=snapshot.clipboard_restore_delay_sec,
    )


def save_settings_form(
    config_store: ConfigStorePort | None,
    form: SettingsFormInput,
    logger: logging.Logger | None = None,
) -> SettingsSaveResult:
    """Parse `form`, validate and persist atomically via `config_store`, and report errors."""
    if config_store is None:
        return SettingsSaveResult(
            ok=False,
            error_message="Settings require a configured ConfigStore.",
        )

    parsed, field_errors = _parse_form(form)
    if field_errors:
        summary = " ".join(field_errors.values())
        if logger is not None:
            logger.warning("Settings validation failed: %s", summary)
        return SettingsSaveResult(ok=False, error_message=summary, field_errors=field_errors)

    try:
        updated = config_store.update(**parsed)
    except ValidationError as exc:
        formatted_errors, summary = _format_validation_error(exc)
        if logger is not None:
            logger.warning("Settings validation failed: %s", summary)
        return SettingsSaveResult(
            ok=False, error_message=summary, field_errors=formatted_errors
        )
    except (ValueError, OSError) as exc:
        message = f"Could not save settings: {one_line(exc)}"
        if logger is not None:
            logger.error("%s", message)
        return SettingsSaveResult(ok=False, error_message=message)

    if logger is not None:
        logger.info(
            "Saved settings (silence_timeout=%gs, max_history=%d, history_interval=%gm, "
            "ideal_flush_words=%d, failsafe_multiplier=%g, restore_delay=%gs)",
            updated.silence_timeout_seconds,
            updated.max_history_messages,
            updated.history_save_interval_minutes,
            updated.ideal_flush_word_count,
            updated.failsafe_flush_multiplier,
            updated.clipboard_restore_delay_sec,
        )
    return SettingsSaveResult(ok=True)


def _parse_form(form: SettingsFormInput) -> tuple[dict[str, int | float], dict[str, str]]:
    parsed: dict[str, int | float] = {}
    errors: dict[str, str] = {}
    for spec in SETTINGS_FIELDS:
        raw = str(getattr(form, spec.key))
        try:
            parsed[spec.key] = spec.parser(raw)
        except ValueError as exc:
            errors[spec.key] = str(exc)
    return parsed, errors


def _format_validation_error(exc: ValidationError) -> tuple[dict[str, str], str]:
    field_errors: dict[str, str] = {}
    messages: list[str] = []
    for err in exc.errors():
        loc = err.get("loc", ())
        field_key = str(loc[0]) if loc else "settings"
        spec = _FIELD_BY_KEY.get(field_key)
        label = spec.label if spec is not None else field_key
        detail = str(err.get("msg", "Invalid value")).strip()
        formatted = f"{label}: {detail}."
        field_errors.setdefault(field_key, formatted)
        messages.append(formatted)
    if not messages:
        return {}, f"Invalid settings: {one_line(exc)}"
    return field_errors, " ".join(messages)

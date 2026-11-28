"""Shared lifecycle utilities for closing resources safely."""

from typing import Protocol


class SupportsClose(Protocol):
    """Any resource that exposes an idempotent or fallible `close` method."""

    def close(self) -> None:
        """Release underlying resource handles."""


def close_quietly(resource: SupportsClose) -> None:
    """Close `resource`, suppressing exceptions raised during teardown."""
    try:
        resource.close()
    except Exception:
        pass

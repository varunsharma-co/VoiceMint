"""Shared text-normalization helpers used across layers."""


def one_line(value: object) -> str:
    """Collapse whitespace in `value` so status and error lines stay single-line."""
    return " ".join(str(value).split())

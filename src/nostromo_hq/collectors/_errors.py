"""Shared structured exception base class for nostromo-hq collectors."""

from __future__ import annotations


class CollectorError(Exception):
    """Structured collector error carrying an HTTP status code and detail message."""

    def __init__(self, status_code: int, detail: str) -> None:
        super().__init__(detail)
        self.status_code = status_code
        self.detail = detail

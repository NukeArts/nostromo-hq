"""Bounded file read and atomic temp-file write helpers for collectors."""

from __future__ import annotations

import contextlib
import os
import tempfile
from pathlib import Path


def read_bounded_bytes(path: Path, max_bytes: int) -> tuple[bytes, bool]:
    """Read at most max_bytes from path without loading the whole file.

    Returns (data, truncated) where truncated is True iff the file contained more
    than max_bytes bytes.
    """
    limit = max(0, int(max_bytes))
    with path.open("rb") as handle:
        raw = handle.read(limit + 1)
    if len(raw) > limit:
        return raw[:limit], True
    return raw, False


def read_bounded_text(
    path: Path,
    max_bytes: int,
    *,
    encoding: str = "utf-8",
    errors: str = "replace",
) -> tuple[str, bool]:
    """Read at most max_bytes from path and decode safely across UTF-8 boundaries."""
    raw, truncated = read_bounded_bytes(path, max_bytes)
    return raw.decode(encoding, errors=errors), truncated


def read_tail_text(
    path: Path,
    max_bytes: int,
    *,
    encoding: str = "utf-8",
    errors: str = "replace",
) -> str:
    """Seek from EOF and read at most max_bytes from path, handling UTF-8 boundaries."""
    limit = max(0, int(max_bytes))
    if limit == 0:
        return ""
    with path.open("rb") as handle:
        handle.seek(0, os.SEEK_END)
        file_size = handle.tell()
        offset = max(0, file_size - limit)
        handle.seek(offset)
        raw = handle.read(limit)
    if offset > 0 and encoding.lower().replace("_", "-") in {"utf-8", "utf8"}:
        # Drop up to 3 leading UTF-8 continuation bytes if seek landed mid-codepoint.
        trim = 0
        while trim < len(raw) and trim < 3 and (raw[trim] & 0xC0) == 0x80:
            trim += 1
        if trim:
            raw = raw[trim:]
    return raw.decode(encoding, errors=errors)


def atomic_write_bytes(path: Path, data: bytes) -> None:
    """Atomically write bytes via a unique sibling temp file and os.replace."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="wb",
            dir=path.parent,
            prefix=f".{path.name}.",
            suffix=".tmp",
            delete=False,
        ) as tmp_file:
            tmp_path = Path(tmp_file.name)
            tmp_file.write(data)
            tmp_file.flush()
        os.replace(tmp_path, path)
        tmp_path = None
    finally:
        if tmp_path is not None:
            with contextlib.suppress(OSError):
                tmp_path.unlink()


def atomic_write_text(path: Path, text: str, *, encoding: str = "utf-8") -> None:
    """Atomically write UTF-8 text via a unique sibling temp file and os.replace."""
    atomic_write_bytes(path, text.encode(encoding))

"""CLI entrypoint for nostromo-hq."""

from __future__ import annotations

import argparse
import logging
from collections.abc import Sequence
from typing import Any

import uvicorn

from nostromo_hq.app import create_app
from nostromo_hq.config import DashboardSettings

logger = logging.getLogger(__name__)


def build_parser() -> argparse.ArgumentParser:
    """Create the CLI argument parser for nostromo-hq."""
    parser = argparse.ArgumentParser(
        prog="nostromo-hq",
        description="Run the read-only nostromo-hq local operational dashboard.",
    )
    parser.add_argument(
        "--host",
        default=None,
        help="Bind address (defaults to NOSTROMO_HQ_HOST or 127.0.0.1).",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=None,
        help="TCP port to bind (defaults to NOSTROMO_HQ_PORT or 8080).",
    )
    parser.add_argument(
        "--ssl-certfile",
        default=None,
        help="Path to PEM TLS certificate file (defaults to NOSTROMO_HQ_SSL_CERTFILE).",
    )
    parser.add_argument(
        "--ssl-keyfile",
        default=None,
        help="Path to PEM TLS private key file (defaults to NOSTROMO_HQ_SSL_KEYFILE).",
    )
    parser.add_argument(
        "--proxy-headers",
        action="store_true",
        default=False,
        help=(
            "Enable Uvicorn X-Forwarded-* header processing behind a trusted reverse proxy "
            "(defaults to NOSTROMO_HQ_PROXY_HEADERS or False)."
        ),
    )
    parser.add_argument(
        "--forwarded-allow-ips",
        default=None,
        help=(
            "Comma-separated trusted proxy IPs for Uvicorn forwarded headers "
            "(defaults to NOSTROMO_HQ_FORWARDED_ALLOW_IPS)."
        ),
    )
    return parser


def main(argv: Sequence[str] | None = None) -> None:
    """Parse CLI arguments, configure logging, and run Uvicorn."""
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    args = build_parser().parse_args(argv)
    try:
        settings = DashboardSettings.from_env(
            host=args.host,
            port=args.port,
            ssl_certfile=args.ssl_certfile,
            ssl_keyfile=args.ssl_keyfile,
            proxy_headers=True if args.proxy_headers else None,
            forwarded_allow_ips=args.forwarded_allow_ips,
        )
    except ValueError as exc:
        logger.error("Invalid configuration: %s", exc)
        raise SystemExit(2) from exc

    app = create_app(settings)

    uvicorn_kwargs: dict[str, Any] = {
        "host": settings.host,
        "port": settings.port,
        "log_level": "info",
        "proxy_headers": settings.proxy_headers,
    }
    if settings.ssl_certfile is not None and settings.ssl_keyfile is not None:
        uvicorn_kwargs["ssl_certfile"] = str(settings.ssl_certfile)
        uvicorn_kwargs["ssl_keyfile"] = str(settings.ssl_keyfile)
    if settings.forwarded_allow_ips is not None:
        uvicorn_kwargs["forwarded_allow_ips"] = settings.forwarded_allow_ips

    scheme = "https" if settings.tls_enabled else "http"
    logger.info(
        "Starting nostromo-hq dashboard on %s://%s:%d",
        scheme,
        settings.host,
        settings.port,
    )
    uvicorn.run(app, **uvicorn_kwargs)


__all__ = ["build_parser", "create_app", "DashboardSettings", "main"]

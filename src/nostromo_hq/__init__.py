"""CLI entrypoint for nostromo-hq."""

from __future__ import annotations

import argparse
import logging
from collections.abc import Sequence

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
    return parser


def main(argv: Sequence[str] | None = None) -> None:
    """Parse CLI arguments, configure logging, and run Uvicorn."""
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    args = build_parser().parse_args(argv)
    settings = DashboardSettings.from_env(host=args.host, port=args.port)
    app = create_app(settings)

    logger.info("Starting nostromo-hq dashboard on http://%s:%d", settings.host, settings.port)
    uvicorn.run(app, host=settings.host, port=settings.port, log_level="info")


__all__ = ["build_parser", "create_app", "DashboardSettings", "main"]

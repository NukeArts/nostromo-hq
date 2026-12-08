"""Read-only application metadata collector for nostromo-hq."""

from __future__ import annotations

import logging
import subprocess

from nostromo_hq.config import DashboardSettings

logger = logging.getLogger(__name__)


def collect_app_commit(settings: DashboardSettings) -> str | None:
    """Return the short Git commit hash for the configured nostromo-hq repository."""
    repo_dir = settings.repo_dir
    if not repo_dir.is_dir():
        logger.warning("Configured repo_dir does not exist or is not a directory: %s", repo_dir)
        return None

    try:
        completed = subprocess.run(
            ["git", "-C", str(repo_dir), "rev-parse", "--short", "HEAD"],
            capture_output=True,
            text=True,
            timeout=settings.subprocess_timeout,
            check=False,
        )
    except subprocess.TimeoutExpired:
        logger.warning(
            "git rev-parse timed out after %.1fs (repo_dir=%s)",
            settings.subprocess_timeout,
            repo_dir,
        )
        return None
    except OSError as exc:
        logger.warning("Failed to execute git rev-parse (repo_dir=%s): %s", repo_dir, exc)
        return None

    if completed.returncode != 0:
        stderr = completed.stderr.strip()
        logger.warning(
            "git rev-parse exited with code %d (repo_dir=%s)%s",
            completed.returncode,
            repo_dir,
            f": {stderr}" if stderr else "",
        )
        return None

    commit = completed.stdout.strip()
    if not commit:
        logger.warning("git rev-parse returned empty commit hash (repo_dir=%s)", repo_dir)
        return None

    return commit

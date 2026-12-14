"""TKT-0274: ide_live_status must stay running between a tool step and the next reply."""

from datetime import UTC, datetime, timedelta

import pytest

from nostromo_hq.collectors import ide_mirror
from nostromo_hq.collectors.ide_mirror import LIVE_RUNNING_WINDOW_SECONDS, _determine_live_status

NOW = datetime(2026, 12, 14, 12, 0, 0, tzinfo=UTC)


def _ev(age: float = 1, **kw: object) -> dict:
    ts = (NOW - timedelta(seconds=age)).strftime("%Y-%m-%dT%H:%M:%SZ")
    return {"created_at": ts, **kw}


def _run(events: list[dict], label: str | None = None) -> tuple:
    return _determine_live_status(events, mtime_utc=NOW, now_utc=NOW, last_step_label=label)


@pytest.mark.parametrize("status", ["DONE", "COMPLETED"])
def test_completed_generic_step_stays_running(status: str) -> None:
    state, ticker, _ = _run([_ev(type="GENERIC", status=status)])
    assert (state, ticker) == ("running", "Processing tool result…")


def test_completed_generic_step_uses_last_step_label() -> None:
    state, ticker, _ = _run([_ev(type="GENERIC", status="DONE")], label="Ran ls")
    assert (state, ticker) == ("running", "Ran ls")


def test_final_reply_is_idle() -> None:
    events = [
        _ev(5, type="GENERIC", status="DONE"),
        _ev(1, type="PLANNER_RESPONSE", status="DONE", content="Hi"),
    ]
    assert _run(events)[0] == "idle"


@pytest.mark.parametrize("status", ["CANCELED", "CANCELLED", "ERROR", "FAILED", "STOPPED"])
def test_cancel_error_is_idle(status: str) -> None:
    assert _run([_ev(type="GENERIC", status=status)])[0] == "idle"


def test_stale_completed_step_is_idle() -> None:
    old = _ev(LIVE_RUNNING_WINDOW_SECONDS + 1, type="GENERIC", status="DONE")
    assert _run([old])[0] == "idle"


def test_boundary_age_is_still_running() -> None:
    edge = _ev(LIVE_RUNNING_WINDOW_SECONDS, type="GENERIC", status="DONE")
    assert _run([edge])[0] == "running"


def test_generic_missing_status_is_idle() -> None:
    assert _run([_ev(type="GENERIC")])[0] == "idle"
    assert _run([_ev(type="GENERIC", status="")])[0] == "idle"


def test_non_generic_done_step_is_idle() -> None:
    assert _run([_ev(type="OTHER_STEP", status="DONE")])[0] == "idle"


def test_user_input_and_empty_unchanged() -> None:
    assert _run([_ev(type="USER_INPUT")])[:2] == ("running", "Thinking…")
    assert _run([])[0] == "idle"
    assert ide_mirror is not None

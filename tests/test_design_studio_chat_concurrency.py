"""Deterministic concurrency limit regression tests for TKT-0312 Design Studio chat."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

import httpx
import pytest

from nostromo_hq.app import create_app
from nostromo_hq.collectors import design_studio_chat as chat_mod
from nostromo_hq.collectors.design_studio_common import DesignStudioError
from nostromo_hq.models import DesignChatRequest
from tests._test_helpers import make_settings

_VALID_REPLY_JSON = json.dumps(
    {
        "reply": "Refined your palette and typography.",
        "proposal": {
            "palette_hexes": ["#0D1117", "#161B22", "#E6EDF3", "#58A6FF"],
            "typography": "Space Grotesk / Inter",
            "mood_summary": "Crisp studio contrast.",
            "style_rules": ["Maintain WCAG AA contrast."],
            "default_theme": "dark",
            "brand_markdown": "---\nmode: custom\ndefault_theme: dark\n---\n\n# Brand\n",
        },
    }
)


def _sample_payload() -> DesignChatRequest:
    return DesignChatRequest(
        mood="Dark Studio",
        default_theme="dark",
        messages=[{"role": "user", "content": "Refine the color palette"}],
    )


def test_run_design_chat_enforces_concurrency_cap_and_releases_on_completion(
    tmp_path: Path,
) -> None:
    """Up to MAX_CONCURRENT_DESIGN_CHATS succeed; 3rd fails fast with 429; slots recover."""
    settings = make_settings(tmp_path, projects=("studio",))

    async def _scenario() -> None:
        assert chat_mod.MAX_CONCURRENT_DESIGN_CHATS == 2
        both_started = asyncio.Event()
        release = asyncio.Event()
        in_flight = 0
        max_seen = 0
        total_calls = 0

        async def _gated_runner(_argv: list[str], _cwd: Path, _timeout: float) -> str:
            nonlocal in_flight, max_seen, total_calls
            total_calls += 1
            in_flight += 1
            max_seen = max(max_seen, in_flight)
            if in_flight == chat_mod.MAX_CONCURRENT_DESIGN_CHATS:
                both_started.set()
            try:
                await release.wait()
                return _VALID_REPLY_JSON
            finally:
                in_flight -= 1

        task1 = asyncio.create_task(
            chat_mod.run_design_chat(
                settings,
                "studio",
                _sample_payload(),
                runner=_gated_runner,
                timeout_seconds=5.0,
            )
        )
        task2 = asyncio.create_task(
            chat_mod.run_design_chat(
                settings,
                "studio",
                _sample_payload(),
                runner=_gated_runner,
                timeout_seconds=5.0,
            )
        )
        try:
            await asyncio.wait_for(both_started.wait(), timeout=2.0)
            assert chat_mod._DESIGN_CHAT_SEMAPHORE.locked() is True
            assert max_seen == 2

            with pytest.raises(DesignStudioError) as exc_info:
                await chat_mod.run_design_chat(
                    settings,
                    "studio",
                    _sample_payload(),
                    runner=_gated_runner,
                    timeout_seconds=5.0,
                )
            assert exc_info.value.status_code == 429
            assert (
                exc_info.value.detail
                == "Too many concurrent UI Designer consultations; try again shortly."
            )
            assert total_calls == 2
        finally:
            release.set()

        r1, r2 = await asyncio.gather(task1, task2)
        assert r1.used_fallback is False
        assert r2.used_fallback is False
        assert chat_mod._DESIGN_CHAT_SEMAPHORE.locked() is False

        # Subsequent consultation after completion succeeds cleanly.
        r3 = await chat_mod.run_design_chat(
            settings,
            "studio",
            _sample_payload(),
            runner=_gated_runner,
            timeout_seconds=5.0,
        )
        assert r3.used_fallback is False
        assert total_calls == 3

    asyncio.run(_scenario())


def test_design_chat_endpoint_returns_429_when_saturated_and_recovers(
    tmp_path: Path,
) -> None:
    """POST /api/projects/{project}/design/chat maps semaphore saturation to HTTP 429."""
    settings = make_settings(tmp_path, projects=("studio",))

    async def _scenario() -> None:
        both_started = asyncio.Event()
        release = asyncio.Event()
        in_flight = 0

        async def _gated_runner(_argv: list[str], _cwd: Path, _timeout: float) -> str:
            nonlocal in_flight
            in_flight += 1
            if in_flight == chat_mod.MAX_CONCURRENT_DESIGN_CHATS:
                both_started.set()
            try:
                await release.wait()
                return _VALID_REPLY_JSON
            finally:
                in_flight -= 1

        app = create_app(
            settings,
            design_chat_runner=_gated_runner,
            design_chat_timeout_seconds=5.0,
        )
        body = {
            "mood": "Dark Studio",
            "default_theme": "dark",
            "messages": [{"role": "user", "content": "Draft brief"}],
        }

        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            req1 = asyncio.create_task(client.post("/api/projects/studio/design/chat", json=body))
            req2 = asyncio.create_task(client.post("/api/projects/studio/design/chat", json=body))
            try:
                await asyncio.wait_for(both_started.wait(), timeout=2.0)

                req3 = await client.post("/api/projects/studio/design/chat", json=body)
                assert req3.status_code == 429
                assert (
                    req3.json()["detail"]
                    == "Too many concurrent UI Designer consultations; try again shortly."
                )
            finally:
                release.set()

            resp1, resp2 = await asyncio.gather(req1, req2)
            assert resp1.status_code == 200
            assert resp2.status_code == 200

            resp4 = await client.post("/api/projects/studio/design/chat", json=body)
            assert resp4.status_code == 200
            assert resp4.json()["used_fallback"] is False

    asyncio.run(_scenario())


def test_run_design_chat_releases_slots_on_error_timeout_and_cancellation(
    tmp_path: Path,
) -> None:
    """Runner exceptions (502), timeouts (504), and task cancellations never leak permits."""
    settings = make_settings(tmp_path, projects=("studio",))

    async def _scenario() -> None:
        # 1. Runner failure -> 502, slot released
        async def _failing_runner(_argv: list[str], _cwd: Path, _timeout: float) -> str:
            raise RuntimeError("boom")

        for _ in range(chat_mod.MAX_CONCURRENT_DESIGN_CHATS + 1):
            with pytest.raises(DesignStudioError) as err_exc:
                await chat_mod.run_design_chat(
                    settings,
                    "studio",
                    _sample_payload(),
                    runner=_failing_runner,
                    timeout_seconds=5.0,
                )
            assert err_exc.value.status_code == 502
        assert chat_mod._DESIGN_CHAT_SEMAPHORE.locked() is False

        # 2. Runner timeout -> 504, slot released
        async def _slow_runner(_argv: list[str], _cwd: Path, _timeout: float) -> str:
            await asyncio.sleep(5.0)
            return _VALID_REPLY_JSON

        for _ in range(chat_mod.MAX_CONCURRENT_DESIGN_CHATS + 1):
            with pytest.raises(DesignStudioError) as timeout_exc:
                await chat_mod.run_design_chat(
                    settings,
                    "studio",
                    _sample_payload(),
                    runner=_slow_runner,
                    timeout_seconds=0.02,
                )
            assert timeout_exc.value.status_code == 504
        assert chat_mod._DESIGN_CHAT_SEMAPHORE.locked() is False

        # 3. Task cancellation while both slots are held -> both permits released
        both_started = asyncio.Event()
        never_set = asyncio.Event()
        started = 0

        async def _blocking_runner(_argv: list[str], _cwd: Path, _timeout: float) -> str:
            nonlocal started
            started += 1
            if started == chat_mod.MAX_CONCURRENT_DESIGN_CHATS:
                both_started.set()
            await never_set.wait()
            return _VALID_REPLY_JSON

        t1 = asyncio.create_task(
            chat_mod.run_design_chat(
                settings,
                "studio",
                _sample_payload(),
                runner=_blocking_runner,
                timeout_seconds=5.0,
            )
        )
        t2 = asyncio.create_task(
            chat_mod.run_design_chat(
                settings,
                "studio",
                _sample_payload(),
                runner=_blocking_runner,
                timeout_seconds=5.0,
            )
        )
        await asyncio.wait_for(both_started.wait(), timeout=2.0)
        assert chat_mod._DESIGN_CHAT_SEMAPHORE.locked() is True

        t1.cancel()
        t2.cancel()
        with pytest.raises(asyncio.CancelledError):
            await t1
        with pytest.raises(asyncio.CancelledError):
            await t2
        assert chat_mod._DESIGN_CHAT_SEMAPHORE.locked() is False

        # Verify both slots are usable concurrently again (zero leaked permits).
        both_restarted = asyncio.Event()
        release_final = asyncio.Event()
        final_in_flight = 0

        async def _final_runner(_argv: list[str], _cwd: Path, _timeout: float) -> str:
            nonlocal final_in_flight
            final_in_flight += 1
            if final_in_flight == chat_mod.MAX_CONCURRENT_DESIGN_CHATS:
                both_restarted.set()
            await release_final.wait()
            return _VALID_REPLY_JSON

        f1 = asyncio.create_task(
            chat_mod.run_design_chat(
                settings,
                "studio",
                _sample_payload(),
                runner=_final_runner,
                timeout_seconds=5.0,
            )
        )
        f2 = asyncio.create_task(
            chat_mod.run_design_chat(
                settings,
                "studio",
                _sample_payload(),
                runner=_final_runner,
                timeout_seconds=5.0,
            )
        )
        try:
            await asyncio.wait_for(both_restarted.wait(), timeout=2.0)
        finally:
            release_final.set()
        res1, res2 = await asyncio.gather(f1, f2)
        assert res1.used_fallback is False
        assert res2.used_fallback is False

    asyncio.run(_scenario())


def test_run_design_chat_default_runner_branch_enforces_semaphore(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Default subprocess runner path (runner=None) is also bounded by _DESIGN_CHAT_SEMAPHORE."""
    settings = make_settings(tmp_path, projects=("studio",))
    monkeypatch.setattr(chat_mod, "_resolve_agy_binary", lambda _s: "/usr/bin/agy")

    async def _scenario() -> None:
        both_started = asyncio.Event()
        release = asyncio.Event()
        in_flight = 0

        async def _fake_subprocess_runner(
            _argv: list[str],
            _cwd: Path,
            _timeout: float,
        ) -> str:
            nonlocal in_flight
            in_flight += 1
            if in_flight == chat_mod.MAX_CONCURRENT_DESIGN_CHATS:
                both_started.set()
            try:
                await release.wait()
                return _VALID_REPLY_JSON
            finally:
                in_flight -= 1

        monkeypatch.setattr(
            chat_mod,
            "_default_design_chat_subprocess_runner",
            _fake_subprocess_runner,
        )

        t1 = asyncio.create_task(
            chat_mod.run_design_chat(settings, "studio", _sample_payload(), timeout_seconds=5.0)
        )
        t2 = asyncio.create_task(
            chat_mod.run_design_chat(settings, "studio", _sample_payload(), timeout_seconds=5.0)
        )
        try:
            await asyncio.wait_for(both_started.wait(), timeout=2.0)
            with pytest.raises(DesignStudioError) as exc_info:
                await chat_mod.run_design_chat(
                    settings, "studio", _sample_payload(), timeout_seconds=5.0
                )
            assert exc_info.value.status_code == 429
        finally:
            release.set()

        r1, r2 = await asyncio.gather(t1, t2)
        assert r1.used_fallback is False
        assert r2.used_fallback is False
        assert chat_mod._DESIGN_CHAT_SEMAPHORE.locked() is False

    asyncio.run(_scenario())

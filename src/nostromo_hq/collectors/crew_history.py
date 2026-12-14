"""Stage pipeline history synthesizer for crew runs."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from nostromo_hq.collectors.crew_parsing import _classify_stage
from nostromo_hq.models import (
    CrewPipelineStep,
    CrewRunStatus,
    CrewStageStep,
)


@dataclass(frozen=True)
class _HistoryCtx:
    """Shared inputs for the stage-history phase helpers."""

    status: CrewRunStatus
    started_at: str | None
    stage_ts: str | None
    terminal_ts: str | None
    exit_code: int | None
    skip_ui: bool
    step_status: Literal["running", "passed", "failed"]

    @property
    def live_exit_code(self) -> int | None:
        return self.exit_code if self.status != "running" else None


def _passed_step(
    stage: str,
    role: str,
    step: CrewPipelineStep,
    cycle: int | None = None,
    **extra: object,
) -> CrewStageStep:
    verdict = "pass" if step == "verify" else None
    return CrewStageStep(
        stage=stage,
        role=role,
        step=step,
        cycle=cycle,
        status="passed",
        verdict=verdict,
        **extra,  # type: ignore[arg-type]
    )


def _current_step(
    ctx: _HistoryCtx,
    stage: str,
    role: str,
    step: CrewPipelineStep,
    *,
    cycle: int | None = None,
    verdict: Literal["pass", "fail"] | None = None,
    started_at: str | None = None,
) -> CrewStageStep:
    return CrewStageStep(
        stage=stage,
        role=role,
        step=step,
        cycle=cycle,
        status=ctx.step_status,
        verdict=verdict,
        started_at=started_at,
        finished_at=ctx.terminal_ts,
        exit_code=ctx.live_exit_code,
    )


def _done_history(
    ctx: _HistoryCtx, *, current_cycle: int | None, is_research: bool
) -> list[CrewStageStep]:
    """Full pipeline for a finished run (stage DONE or empty on success)."""
    if is_research:
        return [
            CrewStageStep(
                stage="RESEARCH",
                role="boss",
                step="boss",
                status="passed" if ctx.status != "failed" else "failed",
                started_at=ctx.started_at,
                finished_at=ctx.terminal_ts,
                exit_code=ctx.exit_code,
            )
        ]
    cycle = current_cycle or 1
    steps = [_passed_step("BOSS-PLAN", "boss", "boss", started_at=ctx.started_at)]
    if not ctx.skip_ui:
        steps.append(_passed_step("UI-DESIGNER", "ui-designer", "design"))
    steps.append(_passed_step(f"DEV-C{cycle}", "dev", "dev", cycle))
    steps.append(_passed_step(f"QA-C{cycle}", "qa", "verify", cycle))
    if not ctx.skip_ui:
        steps.append(_passed_step(f"UI-GRADER-C{cycle}", "ui-grader", "verify", cycle))
    steps.append(
        _passed_step(
            "BOSS-SHIP", "boss", "ship", finished_at=ctx.terminal_ts, exit_code=ctx.exit_code
        )
    )
    return steps


def _verify_history(
    ctx: _HistoryCtx,
    history: list[CrewStageStep],
    classified_tokens: list[tuple[str, str, CrewPipelineStep, int | None]],
    resolved_cycle: int,
    active_roles: list[str],
) -> None:
    verdict: Literal["pass", "fail"] | None = (
        "pass" if ctx.status == "succeeded" else ("fail" if ctx.status == "failed" else None)
    )
    added_verify_roles: set[str] = set()
    for tok, role, _step, cyc in classified_tokens:
        if _step != "verify":
            continue
        added_verify_roles.add(role)
        history.append(
            _current_step(
                ctx,
                tok,
                role,
                "verify",
                cycle=cyc or resolved_cycle,
                verdict=verdict,
                started_at=ctx.stage_ts,
            )
        )
    for role_name, prefix in (("qa", "QA-C"), ("ui-grader", "UI-GRADER-C")):
        if role_name in active_roles and role_name not in added_verify_roles:
            history.append(
                _current_step(
                    ctx,
                    f"{prefix}{resolved_cycle}",
                    role_name,
                    "verify",
                    cycle=resolved_cycle,
                    verdict=verdict,
                    started_at=ctx.stage_ts,
                )
            )


def _synthesize_stage_history(
    *,
    current_stage: str | None,
    current_cycle: int | None,
    active_roles: list[str],
    status: CrewRunStatus,
    started_at: str | None,
    updated_at: str | None,
    finished_at: str | None,
    exit_code: int | None,
    skip_ui: bool = False,
    is_research: bool = False,
) -> list[CrewStageStep]:
    """Synthesize CrewStageStep history from persistent crew-state JSON fields."""
    stage_raw = (current_stage or "").strip().upper()
    if not stage_raw and status != "succeeded":
        return []

    ctx = _HistoryCtx(
        status=status,
        started_at=started_at,
        stage_ts=updated_at or started_at,
        terminal_ts=finished_at or updated_at if status != "running" else None,
        exit_code=exit_code,
        skip_ui=skip_ui,
        step_status=(
            "running" if status == "running" else ("passed" if status == "succeeded" else "failed")
        ),
    )

    if stage_raw == "DONE" or (not stage_raw and status == "succeeded"):
        return _done_history(ctx, current_cycle=current_cycle, is_research=is_research)

    tokens = [tok.strip() for tok in stage_raw.split("+") if tok.strip()]
    classified_tokens: list[tuple[str, str, CrewPipelineStep, int | None]] = []
    for tok in tokens:
        info = _classify_stage(tok)
        if info is not None:
            classified_tokens.append((tok, info[0], info[1], info[2]))

    if not classified_tokens:
        return []

    primary_step = classified_tokens[0][2]
    resolved_cycle = next(
        (cyc for _, _, _, cyc in classified_tokens if cyc is not None),
        current_cycle or 1,
    )

    if primary_step == "boss":
        return [_current_step(ctx, classified_tokens[0][0], "boss", "boss", started_at=started_at)]

    history = [_passed_step("BOSS-PLAN", "boss", "boss", started_at=started_at)]

    if primary_step == "design":
        history.append(
            _current_step(ctx, "UI-DESIGNER", "ui-designer", "design", started_at=ctx.stage_ts)
        )
        return history

    if not skip_ui:
        history.append(_passed_step("UI-DESIGNER", "ui-designer", "design"))

    if primary_step == "dev":
        history.append(
            _current_step(
                ctx,
                classified_tokens[0][0],
                "dev",
                "dev",
                cycle=resolved_cycle,
                started_at=ctx.stage_ts,
            )
        )
        return history

    history.append(_passed_step(f"DEV-C{resolved_cycle}", "dev", "dev", resolved_cycle))

    if primary_step == "verify":
        _verify_history(ctx, history, classified_tokens, resolved_cycle, active_roles)
        return history

    # primary_step == "ship"
    history.append(_passed_step(f"QA-C{resolved_cycle}", "qa", "verify", resolved_cycle))
    if not skip_ui:
        history.append(
            _passed_step(f"UI-GRADER-C{resolved_cycle}", "ui-grader", "verify", resolved_cycle)
        )
    history.append(_current_step(ctx, "BOSS-SHIP", "boss", "ship", started_at=ctx.stage_ts))
    return history

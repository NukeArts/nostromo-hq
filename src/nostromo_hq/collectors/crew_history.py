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

_StepStatus = Literal["running", "passed", "failed"]
_ClassifiedToken = tuple[str, str, CrewPipelineStep, int | None]


@dataclass(frozen=True, slots=True)
class StageSynthesisContext:
    """Input timing and lifecycle context for synthesizing crew stage history."""

    status: CrewRunStatus
    started_at: str | None
    updated_at: str | None
    finished_at: str | None
    exit_code: int | None
    skip_ui: bool = False
    is_research: bool = False


@dataclass(frozen=True, slots=True)
class _StageSynthesisContext:
    status: CrewRunStatus
    step_status: _StepStatus
    started_at: str | None
    stage_ts: str | None
    terminal_ts: str | None
    exit_code: int | None
    skip_ui: bool
    is_research: bool

    @property
    def terminal_exit_code(self) -> int | None:
        return self.exit_code if self.status != "running" else None


def _synthesize_done_history(
    ctx: _StageSynthesisContext,
    current_cycle: int | None,
) -> list[CrewStageStep]:
    if ctx.is_research:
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
    steps: list[CrewStageStep] = [
        CrewStageStep(
            stage="BOSS-PLAN",
            role="boss",
            step="boss",
            status="passed",
            started_at=ctx.started_at,
        )
    ]
    if not ctx.skip_ui:
        steps.append(
            CrewStageStep(
                stage="UI-DESIGNER",
                role="ui-designer",
                step="design",
                status="passed",
            )
        )
    steps.extend(
        [
            CrewStageStep(
                stage=f"DEV-C{cycle}",
                role="dev",
                step="dev",
                cycle=cycle,
                status="passed",
            ),
            CrewStageStep(
                stage=f"QA-C{cycle}",
                role="qa",
                step="verify",
                cycle=cycle,
                status="passed",
                verdict="pass",
            ),
        ]
    )
    if not ctx.skip_ui:
        steps.append(
            CrewStageStep(
                stage=f"UI-GRADER-C{cycle}",
                role="ui-grader",
                step="verify",
                cycle=cycle,
                status="passed",
                verdict="pass",
            )
        )
    steps.append(
        CrewStageStep(
            stage="BOSS-SHIP",
            role="boss",
            step="ship",
            status="passed",
            finished_at=ctx.terminal_ts,
            exit_code=ctx.exit_code,
        )
    )
    return steps


def _classify_stage_tokens(stage_raw: str) -> list[_ClassifiedToken]:
    classified: list[_ClassifiedToken] = []
    for tok in (part.strip() for part in stage_raw.split("+")):
        if not tok:
            continue
        info = _classify_stage(tok)
        if info is not None:
            classified.append((tok, info[0], info[1], info[2]))
    return classified


def _synthesize_verify_steps(
    ctx: _StageSynthesisContext,
    classified_tokens: list[_ClassifiedToken],
    resolved_cycle: int,
    active_roles: list[str],
) -> list[CrewStageStep]:
    verdict: Literal["pass", "fail"] | None = (
        "pass" if ctx.status == "succeeded" else ("fail" if ctx.status == "failed" else None)
    )
    verify_steps: list[CrewStageStep] = []
    added_roles: set[str] = set()
    for tok, role, step_kind, cyc in classified_tokens:
        if step_kind != "verify":
            continue
        added_roles.add(role)
        verify_steps.append(
            CrewStageStep(
                stage=tok,
                role=role,
                step="verify",
                cycle=cyc or resolved_cycle,
                status=ctx.step_status,
                verdict=verdict,
                started_at=ctx.stage_ts,
                finished_at=ctx.terminal_ts,
                exit_code=ctx.terminal_exit_code,
            )
        )
    for role_name, prefix in (("qa", "QA-C"), ("ui-grader", "UI-GRADER-C")):
        if role_name in active_roles and role_name not in added_roles:
            verify_steps.append(
                CrewStageStep(
                    stage=f"{prefix}{resolved_cycle}",
                    role=role_name,
                    step="verify",
                    cycle=resolved_cycle,
                    status=ctx.step_status,
                    verdict=verdict,
                    started_at=ctx.stage_ts,
                    finished_at=ctx.terminal_ts,
                    exit_code=ctx.terminal_exit_code,
                )
            )
    return verify_steps


def _synthesize_ship_steps(
    ctx: _StageSynthesisContext,
    resolved_cycle: int,
) -> list[CrewStageStep]:
    steps: list[CrewStageStep] = [
        CrewStageStep(
            stage=f"QA-C{resolved_cycle}",
            role="qa",
            step="verify",
            cycle=resolved_cycle,
            status="passed",
            verdict="pass",
        )
    ]
    if not ctx.skip_ui:
        steps.append(
            CrewStageStep(
                stage=f"UI-GRADER-C{resolved_cycle}",
                role="ui-grader",
                step="verify",
                cycle=resolved_cycle,
                status="passed",
                verdict="pass",
            )
        )
    steps.append(
        CrewStageStep(
            stage="BOSS-SHIP",
            role="boss",
            step="ship",
            status=ctx.step_status,
            started_at=ctx.stage_ts,
            finished_at=ctx.terminal_ts,
            exit_code=ctx.terminal_exit_code,
        )
    )
    return steps


def _build_stage_history_from_tokens(
    ctx: _StageSynthesisContext,
    classified_tokens: list[_ClassifiedToken],
    resolved_cycle: int,
    active_roles: list[str],
) -> list[CrewStageStep]:
    """Assemble the ordered CrewStageStep pipeline from classified stage tokens."""
    primary_step = classified_tokens[0][2]
    if primary_step == "boss":
        return [
            CrewStageStep(
                stage=classified_tokens[0][0],
                role="boss",
                step="boss",
                status=ctx.step_status,
                started_at=ctx.started_at,
                finished_at=ctx.terminal_ts,
                exit_code=ctx.terminal_exit_code,
            )
        ]

    history: list[CrewStageStep] = [
        CrewStageStep(
            stage="BOSS-PLAN",
            role="boss",
            step="boss",
            status="passed",
            started_at=ctx.started_at,
        )
    ]
    if primary_step == "design":
        history.append(
            CrewStageStep(
                stage="UI-DESIGNER",
                role="ui-designer",
                step="design",
                status=ctx.step_status,
                started_at=ctx.stage_ts,
                finished_at=ctx.terminal_ts,
                exit_code=ctx.terminal_exit_code,
            )
        )
        return history

    if not ctx.skip_ui:
        history.append(
            CrewStageStep(stage="UI-DESIGNER", role="ui-designer", step="design", status="passed")
        )

    if primary_step == "dev":
        history.append(
            CrewStageStep(
                stage=classified_tokens[0][0],
                role="dev",
                step="dev",
                cycle=resolved_cycle,
                status=ctx.step_status,
                started_at=ctx.stage_ts,
                finished_at=ctx.terminal_ts,
                exit_code=ctx.terminal_exit_code,
            )
        )
        return history

    history.append(
        CrewStageStep(
            stage=f"DEV-C{resolved_cycle}",
            role="dev",
            step="dev",
            cycle=resolved_cycle,
            status="passed",
        )
    )
    if primary_step == "verify":
        history.extend(
            _synthesize_verify_steps(ctx, classified_tokens, resolved_cycle, active_roles)
        )
        return history

    history.extend(_synthesize_ship_steps(ctx, resolved_cycle))
    return history


def _synthesize_stage_history(
    current_stage: str | None,
    current_cycle: int | None,
    active_roles: list[str],
    context: StageSynthesisContext,
) -> list[CrewStageStep]:
    """Synthesize CrewStageStep history from persistent crew-state JSON fields."""
    stage_raw = (current_stage or "").strip().upper()
    if not stage_raw and context.status != "succeeded":
        return []

    step_status: _StepStatus = (
        "running"
        if context.status == "running"
        else ("passed" if context.status == "succeeded" else "failed")
    )
    ctx = _StageSynthesisContext(
        status=context.status,
        step_status=step_status,
        started_at=context.started_at,
        stage_ts=context.updated_at or context.started_at,
        terminal_ts=(context.finished_at or context.updated_at)
        if context.status != "running"
        else None,
        exit_code=context.exit_code,
        skip_ui=context.skip_ui,
        is_research=context.is_research,
    )

    if stage_raw == "DONE" or (not stage_raw and context.status == "succeeded"):
        return _synthesize_done_history(ctx, current_cycle)

    classified_tokens = _classify_stage_tokens(stage_raw)
    if not classified_tokens:
        return []

    resolved_cycle = next(
        (cyc for _, _, _, cyc in classified_tokens if cyc is not None),
        current_cycle or 1,
    )
    return _build_stage_history_from_tokens(ctx, classified_tokens, resolved_cycle, active_roles)

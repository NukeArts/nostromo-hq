"""Stage pipeline history synthesizer for crew runs."""

from __future__ import annotations

from typing import Literal

from nostromo_hq.collectors.crew_parsing import _classify_stage
from nostromo_hq.models import (
    CrewPipelineStep,
    CrewRunStatus,
    CrewStageStep,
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

    terminal_ts = finished_at or updated_at if status != "running" else None
    stage_ts = updated_at or started_at
    step_status: Literal["running", "passed", "failed"] = (
        "running" if status == "running" else ("passed" if status == "succeeded" else "failed")
    )

    if stage_raw == "DONE" or (not stage_raw and status == "succeeded"):
        if is_research:
            return [
                CrewStageStep(
                    stage="RESEARCH",
                    role="boss",
                    step="boss",
                    status="passed" if status != "failed" else "failed",
                    started_at=started_at,
                    finished_at=terminal_ts,
                    exit_code=exit_code,
                )
            ]
        cycle = current_cycle or 1
        steps: list[CrewStageStep] = [
            CrewStageStep(
                stage="BOSS-PLAN",
                role="boss",
                step="boss",
                status="passed",
                started_at=started_at,
            )
        ]
        if not skip_ui:
            steps.append(
                CrewStageStep(
                    stage="UI-DESIGNER",
                    role="ui-designer",
                    step="design",
                    status="passed",
                )
            )
        steps.append(
            CrewStageStep(
                stage=f"DEV-C{cycle}",
                role="dev",
                step="dev",
                cycle=cycle,
                status="passed",
            )
        )
        steps.append(
            CrewStageStep(
                stage=f"QA-C{cycle}",
                role="qa",
                step="verify",
                cycle=cycle,
                status="passed",
                verdict="pass",
            )
        )
        if not skip_ui:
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
                finished_at=terminal_ts,
                exit_code=exit_code,
            )
        )
        return steps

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

    history: list[CrewStageStep] = []

    if primary_step == "boss":
        boss_stage = classified_tokens[0][0]
        history.append(
            CrewStageStep(
                stage=boss_stage,
                role="boss",
                step="boss",
                status=step_status,
                started_at=started_at,
                finished_at=terminal_ts,
                exit_code=exit_code if status != "running" else None,
            )
        )
        return history

    history.append(
        CrewStageStep(
            stage="BOSS-PLAN",
            role="boss",
            step="boss",
            status="passed",
            started_at=started_at,
        )
    )

    if primary_step == "design":
        history.append(
            CrewStageStep(
                stage="UI-DESIGNER",
                role="ui-designer",
                step="design",
                status=step_status,
                started_at=stage_ts,
                finished_at=terminal_ts,
                exit_code=exit_code if status != "running" else None,
            )
        )
        return history

    if not skip_ui:
        history.append(
            CrewStageStep(
                stage="UI-DESIGNER",
                role="ui-designer",
                step="design",
                status="passed",
            )
        )

    if primary_step == "dev":
        dev_tok = classified_tokens[0][0]
        history.append(
            CrewStageStep(
                stage=dev_tok,
                role="dev",
                step="dev",
                cycle=resolved_cycle,
                status=step_status,
                started_at=stage_ts,
                finished_at=terminal_ts,
                exit_code=exit_code if status != "running" else None,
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
        verdict: Literal["pass", "fail"] | None = (
            "pass" if status == "succeeded" else ("fail" if status == "failed" else None)
        )
        added_verify_roles: set[str] = set()
        for tok, role, _step, cyc in classified_tokens:
            if _step != "verify":
                continue
            added_verify_roles.add(role)
            history.append(
                CrewStageStep(
                    stage=tok,
                    role=role,
                    step="verify",
                    cycle=cyc or resolved_cycle,
                    status=step_status,
                    verdict=verdict,
                    started_at=stage_ts,
                    finished_at=terminal_ts,
                    exit_code=exit_code if status != "running" else None,
                )
            )
        for role_name, prefix in (("qa", "QA-C"), ("ui-grader", "UI-GRADER-C")):
            if role_name in active_roles and role_name not in added_verify_roles:
                history.append(
                    CrewStageStep(
                        stage=f"{prefix}{resolved_cycle}",
                        role=role_name,
                        step="verify",
                        cycle=resolved_cycle,
                        status=step_status,
                        verdict=verdict,
                        started_at=stage_ts,
                        finished_at=terminal_ts,
                        exit_code=exit_code if status != "running" else None,
                    )
                )
        return history

    # primary_step == "ship"
    history.append(
        CrewStageStep(
            stage=f"QA-C{resolved_cycle}",
            role="qa",
            step="verify",
            cycle=resolved_cycle,
            status="passed",
            verdict="pass",
        )
    )
    if not skip_ui:
        history.append(
            CrewStageStep(
                stage=f"UI-GRADER-C{resolved_cycle}",
                role="ui-grader",
                step="verify",
                cycle=resolved_cycle,
                status="passed",
                verdict="pass",
            )
        )
    history.append(
        CrewStageStep(
            stage="BOSS-SHIP",
            role="boss",
            step="ship",
            status=step_status,
            started_at=stage_ts,
            finished_at=terminal_ts,
            exit_code=exit_code if status != "running" else None,
        )
    )
    return history

"""Commit-aware Outer Quality Chain Manager (Refactor -> Security -> CVE Watch)."""

from __future__ import annotations

import contextlib
import copy
import logging
import threading
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from nostromo_hq.collectors._errors import CollectorError
from nostromo_hq.collectors._loop_resume import (
    DEFAULT_MAX_ROUNDS,
    DEFAULT_TARGET_SEVERITY,
    MAX_MAX_ROUNDS,
    MIN_MAX_ROUNDS,
    NON_TERMINAL_PHASES,
    SEVERITY_MATCH_SETS,
    _safe_int,
    _utc_iso,
)
from nostromo_hq.collectors._overnight_quality import (
    queue_overnight_low_findings,
    should_queue_overnight_low,
)
from nostromo_hq.collectors._quality_chain_state import (
    ACTIVE_STAGES,
    DEFAULT_CHAIN_POLL_INTERVAL_SEC,
    STAGE_ORDER,
    VALID_TRIGGERS,
    QualityChainError,
    chain_state_to_model,
    clean_commit,
    clean_opt_str,
    default_chain_state,
    derive_loop_metrics,
    discover_workspace_projects,
    head_already_checked,
    parse_iso_epoch,
    persist_chain_state,
    read_bounded_json_file,
    read_git_head,
    resolve_project_dir,
    sanitize_chain_state,
)
from nostromo_hq.collectors._quality_chain_state import (
    MAX_CHAIN_STATE_BYTES as MAX_CHAIN_STATE_BYTES,
)
from nostromo_hq.config import DashboardSettings
from nostromo_hq.models.agents import StandaloneAgentRun
from nostromo_hq.models.quality_chain import (
    QualityChainItem,
    QualityChainOvernightResponse,
    QualityChainSeverity,
    QualityChainsPayload,
    QualityChainTrigger,
)


@dataclass(frozen=True, slots=True)
class _LoopStageRunSpec:
    """Parameters for running a single refactor or security loop stage inside a chain."""

    proj: str
    project_dir: Path
    token: str
    stop_ev: threading.Event
    stage_name: str
    loop_mgr: Any
    target_severity: str
    max_rounds: int
    cross_check: bool = False


logger = logging.getLogger(__name__)

HeadResolverFn = Callable[[Path], str | None]


class QualityChainManager:
    """Manage commit-aware outer Quality Chains (Refactor -> Security -> CVE)."""

    def __init__(
        self,
        settings: DashboardSettings,
        *,
        refactor_loop_manager: Any | None = None,
        security_loop_manager: Any | None = None,
        cve_researcher_manager: Any | None = None,
        head_resolver: HeadResolverFn | None = None,
        poll_interval_sec: float = DEFAULT_CHAIN_POLL_INTERVAL_SEC,
    ) -> None:
        self._settings = settings
        self._refactor_mgr = refactor_loop_manager
        self._security_mgr = security_loop_manager
        self._cve_mgr = cve_researcher_manager
        self._head_resolver = head_resolver
        self._poll_interval_sec = max(0.005, float(poll_interval_sec))
        self._lock = threading.Lock()
        self._states: dict[str, dict[str, Any]] = {}
        self._stop_events: dict[str, threading.Event] = {}
        self._active_tokens: dict[str, str] = {}

    def _resolve_head(self, project_dir: Path) -> str | None:
        if self._head_resolver is not None:
            return clean_commit(self._head_resolver(project_dir))
        return read_git_head(self._settings, project_dir, timeout=self._settings.subprocess_timeout)

    def _persist_locked(self, project: str, state: dict[str, Any]) -> None:
        persist_chain_state(self._settings.quality_chains_dir, project, state)

    def _get_or_load_locked(self, project: str) -> dict[str, Any]:
        if project in self._states:
            return self._states[project]
        chains_dir = self._settings.quality_chains_dir
        if chains_dir.exists() and not chains_dir.is_symlink() and chains_dir.is_dir():
            raw = read_bounded_json_file(chains_dir / f"{project}.json", chains_dir.resolve())
            if raw is not None:
                state, recovered = sanitize_chain_state(project, raw)
                self._states[project] = state
                if recovered:
                    with contextlib.suppress(OSError, QualityChainError):
                        self._persist_locked(project, state)
                return state
        self._states[project] = default_chain_state(project)
        return self._states[project]

    def list_chains(self) -> QualityChainsPayload:
        """Return Quality Chain status for all workspace projects."""
        workspace_projects = discover_workspace_projects(self._settings.workspace_dir)
        heads = {name: self._resolve_head(pdir) for name, pdir in workspace_projects}

        items: list[QualityChainItem] = []
        with self._lock:
            for name, _pdir in workspace_projects:
                st = copy.deepcopy(self._get_or_load_locked(name))
                if st.get("running") and name not in self._active_tokens:
                    st["running"] = False
                items.append(chain_state_to_model(st, head_commit=heads.get(name)))

        items.sort(
            key=lambda item: (
                0 if item.running else 1,
                -parse_iso_epoch(item.updated_at or item.finished_at or item.started_at),
                item.project.lower(),
            )
        )
        return QualityChainsPayload(
            chains=items,
            active_count=sum(1 for item in items if item.running),
            total_count=len(items),
            generated_at=_utc_iso(),
        )

    def get_status(self, project_name: str) -> QualityChainItem:
        project_dir = resolve_project_dir(self._settings.workspace_dir, project_name)
        proj = project_dir.name
        head = self._resolve_head(project_dir)
        with self._lock:
            st = copy.deepcopy(self._get_or_load_locked(proj))
            if st.get("running") and proj not in self._active_tokens:
                st["running"] = False
        return chain_state_to_model(st, head_commit=head)

    def list_active_runs(self) -> list[StandaloneAgentRun]:
        with self._lock:
            runs = [
                StandaloneAgentRun(
                    run_id=f"quality-chain:{proj}",
                    agent_type="quality-chain",
                    agent_label="Quality Chain",
                    project=proj,
                    status="running",
                    started_at=st.get("started_at"),
                    source="cli" if st.get("trigger") == "overnight" else "ui",
                    summary=f"Stage: {str(st.get('stage') or 'refactor').upper()}",
                )
                for proj, st in self._states.items()
                if st.get("running") and proj in self._active_tokens
            ]
        return sorted(runs, key=lambda item: item.project.lower())

    def start_chain(
        self,
        project_name: str,
        *,
        force: bool = False,
        trigger: QualityChainTrigger = "manual",
        target_severity: str = DEFAULT_TARGET_SEVERITY,
        max_rounds: int = DEFAULT_MAX_ROUNDS,
        cross_check: bool = False,
    ) -> QualityChainItem:
        """Start the Refactor -> Security -> CVE chain, or skip immediately if HEAD is clean."""
        project_dir = resolve_project_dir(self._settings.workspace_dir, project_name)
        proj = project_dir.name
        sev = str(target_severity or DEFAULT_TARGET_SEVERITY).strip().lower()
        if sev not in SEVERITY_MATCH_SETS:
            raise QualityChainError(400, f"Invalid target_severity {target_severity!r}.")
        if type(max_rounds) is not int or not (MIN_MAX_ROUNDS <= max_rounds <= MAX_MAX_ROUNDS):
            raise QualityChainError(400, "max_rounds must be between 1 and 5.")
        trig = str(trigger or "manual").strip().lower()
        if trig not in VALID_TRIGGERS:
            raise QualityChainError(400, f"Invalid trigger {trigger!r}.")

        queue_low = trig == "overnight" and should_queue_overnight_low(self._settings, sev)
        head = self._resolve_head(project_dir)
        with self._lock:
            existing = self._get_or_load_locked(proj)
            if existing.get("running") and proj in self._active_tokens:
                raise QualityChainError(409, f"A quality chain is already running for '{proj}'.")

            now = _utc_iso()
            if not force and head_already_checked(existing, head, queue_low=queue_low):
                existing.update(
                    running=False,
                    stage="skipped_clean",
                    force=False,
                    trigger=trig,
                    head_commit=head,
                    stop_requested=False,
                    resume_on_restart=False,
                    updated_at=now,
                    finished_at=now,
                    last_error=None,
                )
                for s_name in STAGE_ORDER:
                    existing["stages"][s_name] = {
                        "status": "skipped",
                        "started_at": None,
                        "finished_at": now,
                        "rounds": 0,
                        "bounces": 0,
                        "summary": "HEAD already clean",
                    }
                self._persist_locked(proj, existing)
                return chain_state_to_model(copy.deepcopy(existing), head_commit=head)

            token, stop_ev = uuid.uuid4().hex, threading.Event()
            state = default_chain_state(proj)
            state.update(
                running=True,
                stage="refactor",
                force=bool(force),
                trigger=trig,
                head_commit=head,
                last_clean_refactor_commit=existing.get("last_clean_refactor_commit"),
                last_clean_security_commit=existing.get("last_clean_security_commit"),
                last_clean_chain_commit=existing.get("last_clean_chain_commit"),
                last_overnight_low_commit=existing.get("last_overnight_low_commit"),
                queue_low_to_overnight_pool=queue_low,
                target_severity=sev,
                max_rounds=max_rounds,
                cross_check=cross_check is True,
                started_at=now,
                updated_at=now,
                finished_at=None,
                last_error=None,
                stop_requested=False,
                resume_on_restart=False,
            )
            state["stages"]["refactor"].update(status="running", started_at=now)
            self._states[proj] = state
            self._stop_events[proj] = stop_ev
            self._active_tokens[proj] = token
            self._persist_locked(proj, state)
            snapshot = copy.deepcopy(state)

        threading.Thread(
            target=self._run_chain_worker,
            args=(proj, project_dir, token, stop_ev, "refactor"),
            daemon=True,
            name=f"quality-chain-{proj}",
        ).start()
        return chain_state_to_model(snapshot, head_commit=head)

    def stop_chain(self, project_name: str) -> QualityChainItem:
        """Stop an active quality chain and its active inner loop stage."""
        project_dir = resolve_project_dir(self._settings.workspace_dir, project_name)
        proj = project_dir.name
        active_stage: str | None = None
        with self._lock:
            state = self._get_or_load_locked(proj)
            if (ev := self._stop_events.get(proj)) is not None:
                ev.set()
            if state.get("running"):
                active_stage = str(state.get("stage") or "")
                now = _utc_iso()
                if active_stage in ACTIVE_STAGES:
                    st_info = state["stages"][active_stage]
                    if st_info.get("status") == "running":
                        st_info.update(status="failed", finished_at=now, summary="Stopped")
                self._finish_locked(proj, state, "stopped", stop_requested=True)
            snapshot = copy.deepcopy(state)

        if active_stage == "refactor" and self._refactor_mgr is not None:
            with contextlib.suppress(Exception):
                self._refactor_mgr.stop_loop(proj)
        elif active_stage == "security" and self._security_mgr is not None:
            with contextlib.suppress(Exception):
                self._security_mgr.stop_loop(proj)

        return chain_state_to_model(snapshot, head_commit=self._resolve_head(project_dir))

    def shutdown(self, *, preserve_for_resume: bool = False) -> None:
        """Gracefully stop background chain workers, optionally preserving state for restart."""
        with self._lock:
            for proj, ev in list(self._stop_events.items()):
                ev.set()
                if (st := self._states.get(proj)) and st.get("running"):
                    with contextlib.suppress(Exception):
                        if preserve_for_resume and not st.get("stop_requested"):
                            st["resume_on_restart"] = True
                            st["updated_at"] = _utc_iso()
                            self._persist_locked(proj, st)
                        else:
                            self._finish_locked(proj, st, "stopped", stop_requested=True)
            self._active_tokens.clear()

    def resume_interrupted_chains(self) -> list[str]:
        """Auto-resume chains preserved across a graceful nostromo-hq server restart."""
        chains_dir = self._settings.quality_chains_dir
        if not chains_dir.exists() or chains_dir.is_symlink() or not chains_dir.is_dir():
            return []
        try:
            resolved_dir = chains_dir.resolve()
            entries = sorted(chains_dir.iterdir(), key=lambda p: p.name)
        except OSError as exc:
            logger.warning("Unable to scan quality-chains dir %s for resume: %s", chains_dir, exc)
            return []

        resumed: list[str] = []
        for entry in entries:
            if entry.name.startswith(".") or entry.suffix != ".json":
                continue
            raw = read_bounded_json_file(entry, resolved_dir)
            if raw is None or not raw.get("running") or not raw.get("resume_on_restart"):
                continue
            if raw.get("stop_requested"):
                continue
            stage = str(raw.get("stage") or "").strip().lower()
            if stage not in ACTIVE_STAGES:
                continue
            project_name = str(raw.get("project") or entry.stem).strip()
            try:
                project_dir = resolve_project_dir(self._settings.workspace_dir, project_name)
                proj = project_dir.name
            except QualityChainError:
                continue

            state, _ = sanitize_chain_state(proj, raw, preserve_running_if_resumable=True)
            state.update(
                running=True,
                stage=stage,
                resume_on_restart=False,
                stop_requested=False,
                updated_at=_utc_iso(),
                finished_at=None,
            )
            token, stop_ev = uuid.uuid4().hex, threading.Event()
            with self._lock:
                if proj in self._active_tokens:
                    continue
                self._states[proj] = state
                self._stop_events[proj] = stop_ev
                self._active_tokens[proj] = token
                with contextlib.suppress(Exception):
                    self._persist_locked(proj, state)

            logger.info("Auto-resuming quality chain for %s at stage '%s'", proj, stage)
            threading.Thread(
                target=self._run_chain_worker,
                args=(proj, project_dir, token, stop_ev, stage),
                daemon=True,
                name=f"quality-chain-{proj}",
            ).start()
            resumed.append(proj)
        return resumed

    def trigger_overnight_chains(
        self,
        *,
        max_concurrent: int = 1,
        force: bool = False,
        target_severity: QualityChainSeverity = DEFAULT_TARGET_SEVERITY,
    ) -> QualityChainOvernightResponse:
        """Start overnight Quality Chains for changed workspace repos up to concurrency cap."""
        cap = max(1, min(4, int(max_concurrent)))
        queue_low = should_queue_overnight_low(self._settings, target_severity)
        workspace_projects = discover_workspace_projects(self._settings.workspace_dir)
        started: list[str] = []
        skipped_clean: list[str] = []
        skipped_busy: list[str] = []
        queued: list[str] = []
        errors: dict[str, str] = {}

        with self._lock:
            running_count = sum(
                1
                for proj, st in self._states.items()
                if st.get("running") and proj in self._active_tokens
            )

        for proj, pdir in workspace_projects:
            head = self._resolve_head(pdir)
            with self._lock:
                existing = self._get_or_load_locked(proj)
                is_running = bool(existing.get("running") and proj in self._active_tokens)
                already_checked = head_already_checked(existing, head, queue_low=queue_low)
            if is_running:
                skipped_busy.append(proj)
                continue
            if not force and already_checked:
                skipped_clean.append(proj)
                continue
            if running_count >= cap:
                queued.append(proj)
                continue
            try:
                res = self.start_chain(
                    proj, force=force, trigger="overnight", target_severity=target_severity
                )
                if res.stage == "skipped_clean":
                    skipped_clean.append(proj)
                else:
                    started.append(proj)
                    running_count += 1
            except (QualityChainError, OSError, ValueError, RuntimeError) as exc:
                if isinstance(exc, QualityChainError) and exc.status_code == 409:
                    skipped_busy.append(proj)
                else:
                    if not isinstance(exc, QualityChainError):
                        logger.warning("Overnight chain start failed for %s: %s", proj, exc)
                    errors[proj] = str(exc)[:240]

        return QualityChainOvernightResponse(
            started=started,
            skipped_clean=skipped_clean,
            skipped_busy=skipped_busy,
            queued=queued,
            errors=errors,
        )

    def _finish_locked(
        self,
        proj: str,
        state: dict[str, Any],
        stage: str,
        *,
        error: str | None = None,
        stop_requested: bool | None = None,
    ) -> None:
        now = _utc_iso()
        state.update(
            running=False,
            stage=stage,
            resume_on_restart=False,
            finished_at=now,
            updated_at=now,
        )
        if stop_requested is not None:
            state["stop_requested"] = stop_requested
        if error is not None or stage == "clean":
            state["last_error"] = error
        self._active_tokens.pop(proj, None)
        self._persist_locked(proj, state)

    def _mutate(self, proj: str, token: str, mutator: Callable[[dict[str, Any]], None]) -> bool:
        with self._lock:
            st = self._states.get(proj)
            if self._active_tokens.get(proj) != token or st is None or st.get("stop_requested"):
                return False
            mutator(st)
            st["updated_at"] = _utc_iso()
            self._persist_locked(proj, st)
            return True

    def _finalize(self, proj: str, token: str, stage: str, *, error: str | None = None) -> None:
        with self._lock:
            st = self._states.get(proj)
            if self._active_tokens.get(proj) == token and st is not None:
                self._finish_locked(proj, st, stage, error=error)

    def _ensure_loop_stage_started(self, spec: _LoopStageRunSpec) -> bool:
        """Start the underlying audit loop if not already running; finalize on fatal error."""
        status = spec.loop_mgr.get_status(spec.proj)
        if status.get("running"):
            return True
        try:
            spec.loop_mgr.start_loop(
                spec.proj,
                target_severity=spec.target_severity,
                max_rounds=spec.max_rounds,
                stop_on_no_progress=True,
                **({"cross_check": True} if spec.cross_check else {}),
            )
            return True
        except (CollectorError, OSError, ValueError, RuntimeError) as exc:
            if isinstance(exc, CollectorError) and exc.status_code == 409:
                return True
            if not isinstance(exc, CollectorError):
                logger.warning("Stage %s failed for %s: %s", spec.stage_name, spec.proj, exc)
            msg = str(exc) or f"{spec.stage_name} start failed."
            self._mark_stage_failed_and_finalize(spec.proj, spec.token, spec.stage_name, msg[:240])
            return False

    def _complete_clean_loop_stage(
        self,
        spec: _LoopStageRunSpec,
        rounds: int,
        bounces: int,
    ) -> bool:
        """Persist clean completion and HEAD commit marker for a finished loop stage."""
        new_head = self._resolve_head(spec.project_dir)
        done_now = _utc_iso()
        commit_field = (
            "last_clean_refactor_commit"
            if spec.stage_name == "refactor"
            else "last_clean_security_commit"
        )

        def _apply_done(st: dict[str, Any]) -> None:
            if new_head:
                st[commit_field] = new_head
                st["head_commit"] = new_head
            st["stages"][spec.stage_name].update(
                status="done",
                finished_at=done_now,
                rounds=rounds,
                bounces=bounces,
                summary=f"Clean · R{max(1, rounds)}",
            )

        return self._mutate(spec.proj, spec.token, _apply_done)

    def _run_loop_stage(self, spec: _LoopStageRunSpec) -> bool:
        if spec.loop_mgr is None:
            self._mark_stage_failed_and_finalize(
                spec.proj,
                spec.token,
                spec.stage_name,
                f"{spec.stage_name.title()} loop manager is unavailable.",
            )
            return False

        now = _utc_iso()
        if not self._mutate(
            spec.proj,
            spec.token,
            lambda st: (
                st.__setitem__("stage", spec.stage_name),
                st["stages"][spec.stage_name].update(
                    status="running",
                    started_at=st["stages"][spec.stage_name].get("started_at") or now,
                    finished_at=None,
                    summary="Running…",
                ),
            ),
        ):
            return False

        if not self._ensure_loop_stage_started(spec):
            return False

        while not spec.stop_ev.is_set():
            status = spec.loop_mgr.get_status(spec.proj)
            rounds, bounces = derive_loop_metrics(status)
            phase = str(status.get("phase") or "idle").strip().lower()
            is_running = bool(status.get("running")) or phase in NON_TERMINAL_PHASES

            if not self._mutate(
                spec.proj,
                spec.token,
                lambda st, r=rounds, b=bounces, p=phase: st["stages"][spec.stage_name].update(
                    rounds=r, bounces=b, summary=f"R{max(1, r)} · {p.replace('_', ' ')}"
                ),
            ):
                return False

            if not is_running:
                if phase == "clean":
                    return self._complete_clean_loop_stage(spec, rounds, bounces)
                err = (
                    clean_opt_str(status.get("last_error"))
                    or clean_opt_str(status.get("friction_summary"))
                    or f"{spec.stage_name.title()} loop ended in state '{phase}'."
                )
                self._mark_stage_failed_and_finalize(
                    spec.proj,
                    spec.token,
                    spec.stage_name,
                    err,
                    chain_stage="stopped" if phase == "stopped" else "failed",
                    rounds=rounds,
                    bounces=bounces,
                )
                return False

            spec.stop_ev.wait(timeout=self._poll_interval_sec)
        return False

    def _run_cve_stage(
        self,
        *,
        proj: str,
        project_dir: Path,
        token: str,
        stop_ev: threading.Event,
        trigger: str,
        can_queue_low: Callable[[], bool],
    ) -> bool:
        if self._cve_mgr is None:
            self._mark_stage_failed_and_finalize(
                proj, token, "cve", "CVE researcher manager is unavailable."
            )
            return False

        now = _utc_iso()
        if not self._mutate(
            proj,
            token,
            lambda st: (
                st.__setitem__("stage", "cve"),
                st["stages"]["cve"].update(
                    status="running",
                    started_at=st["stages"]["cve"].get("started_at") or now,
                    finished_at=None,
                    summary="Scanning dependencies…",
                ),
            ),
        ):
            return False

        cve_trigger = "scheduled" if trigger == "overnight" else "manual"
        report = None
        while not stop_ev.is_set():
            try:
                if getattr(self._cve_mgr.get_status(), "running", False):
                    stop_ev.wait(timeout=self._poll_interval_sec)
                    continue
                report = self._cve_mgr.run_scan_sync(trigger=cve_trigger, project=proj)
                break
            except (CollectorError, OSError, ValueError, RuntimeError) as exc:
                if isinstance(exc, CollectorError) and exc.status_code == 409:
                    stop_ev.wait(timeout=self._poll_interval_sec)
                    continue
                if not isinstance(exc, CollectorError):
                    logger.warning("Quality chain CVE scan failed for %s: %s", proj, exc)
                msg = str(exc) or "CVE scan failed."
                self._mark_stage_failed_and_finalize(proj, token, "cve", msg[:240])
                return False

        if stop_ev.is_set() or report is None:
            return False
        if getattr(report, "status", "error") != "ok":
            err = clean_opt_str(getattr(report, "error", None)) or "CVE scan returned error."
            self._mark_stage_failed_and_finalize(proj, token, "cve", err)
            return False

        findings = list(getattr(report, "findings", None) or [])
        proj_findings = [
            f
            for f in findings
            if not getattr(f, "projects", None) or proj in getattr(f, "projects", [])
        ]
        unaddressed = [
            f
            for f in proj_findings
            if str(getattr(f, "severity", "")).lower() in {"critical", "high"}
            and not getattr(f, "ticket_id", None)
        ]
        if unaddressed:
            cnt = len(unaddressed)
            noun = "advisory" if cnt == 1 else "advisories"
            err = f"CVE Watch found {cnt} unaddressed critical/high {noun}."
            self._mark_stage_failed_and_finalize(
                proj, token, "cve", err, summary=f"{cnt} crit/high"
            )
            return False

        final_head = self._resolve_head(project_dir)
        low_checked, queue_error = False, None
        if can_queue_low():
            low_checked, queue_error = queue_overnight_low_findings(
                self._settings, proj, can_queue=can_queue_low
            )
        done_now = _utc_iso()
        total_proj = len(proj_findings)
        summary = "Clean · 0 advisories" if total_proj == 0 else f"Clean · {total_proj} low/med"

        with self._lock:
            st = self._states.get(proj)
            if self._active_tokens.get(proj) != token or st is None or st.get("stop_requested"):
                return False
            effective_head = final_head or clean_commit(st.get("head_commit"))
            if effective_head:
                st["head_commit"] = effective_head
                st["last_clean_chain_commit"] = effective_head
            if low_checked and final_head:
                st["last_overnight_low_commit"] = final_head
            st["stages"]["cve"].update(
                status="done", finished_at=done_now, rounds=1, bounces=0, summary=summary
            )
            self._finish_locked(proj, st, "failed" if queue_error else "clean", error=queue_error)
        return queue_error is None

    def _mark_stage_failed_and_finalize(
        self,
        proj: str,
        token: str,
        stage_name: str,
        error: str,
        *,
        chain_stage: str = "failed",
        rounds: int | None = None,
        bounces: int | None = None,
        summary: str | None = None,
    ) -> None:
        now = _utc_iso()
        with self._lock:
            st = self._states.get(proj)
            if self._active_tokens.get(proj) != token or st is None:
                return
            stage_entry = st["stages"][stage_name]
            stage_entry["status"] = "failed"
            stage_entry["finished_at"] = now
            if rounds is not None:
                stage_entry["rounds"] = rounds
            if bounces is not None:
                stage_entry["bounces"] = bounces
            stage_entry["summary"] = (summary or error)[:120]
            self._finish_locked(proj, st, chain_stage, error=error[:240])

    def _run_chain_worker(
        self,
        proj: str,
        project_dir: Path,
        token: str,
        stop_ev: threading.Event,
        start_stage: str,
    ) -> None:
        with self._lock:
            st = self._states.get(proj)
            if st is None or self._active_tokens.get(proj) != token:
                return
            sev = str(st.get("target_severity") or DEFAULT_TARGET_SEVERITY)
            max_rounds = _safe_int(st.get("max_rounds"), DEFAULT_MAX_ROUNDS, minimum=1)
            trigger = str(st.get("trigger") or "manual")
            cross_check = st.get("cross_check") is True
            queue_low = trigger == "overnight" and (
                sev == "low" or st.get("queue_low_to_overnight_pool") is True
            )

        def can_queue_low() -> bool:
            return (
                queue_low
                and not stop_ev.is_set()
                and should_queue_overnight_low(self._settings, sev)
            )

        try:
            start_idx = STAGE_ORDER.index(start_stage) if start_stage in STAGE_ORDER else 0
            for stage_name in STAGE_ORDER[start_idx:]:
                if stop_ev.is_set():
                    return
                if stage_name in {"refactor", "security"}:
                    ok = self._run_loop_stage(
                        _LoopStageRunSpec(
                            proj=proj,
                            project_dir=project_dir,
                            token=token,
                            stop_ev=stop_ev,
                            stage_name=stage_name,
                            loop_mgr=(
                                self._refactor_mgr
                                if stage_name == "refactor"
                                else self._security_mgr
                            ),
                            target_severity=DEFAULT_TARGET_SEVERITY if queue_low else sev,
                            max_rounds=max_rounds,
                            cross_check=cross_check and stage_name == "security",
                        )
                    )
                else:
                    ok = self._run_cve_stage(
                        proj=proj,
                        project_dir=project_dir,
                        token=token,
                        stop_ev=stop_ev,
                        trigger=trigger,
                        can_queue_low=can_queue_low,
                    )
                if not ok:
                    return
        except Exception as exc:
            logger.exception("Quality chain worker failed for %s", proj)
            self._finalize(proj, token, "failed", error=str(exc)[:240] or "Unexpected chain error.")

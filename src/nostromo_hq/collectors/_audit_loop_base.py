"""Shared bounded autonomous Audit <-> Fix loop state machine base class."""

from __future__ import annotations

import contextlib
import copy
import json
import logging
import os
import subprocess
import tempfile
import threading
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from nostromo_hq.collectors._audit_base import (
    _MAX_REPORT_BYTES,
    AuditError,
    parse_audit_findings,
    resolve_project_dir,
)
from nostromo_hq.collectors._file_io import read_bounded_text
from nostromo_hq.collectors._loop_resume import (
    ACTIVE_TICKET_STATUSES,
    DEFAULT_MAX_ROUNDS,
    DEFAULT_POLL_INTERVAL_SEC,
    DEFAULT_TARGET_SEVERITY,
    MAX_MAX_ROUNDS,
    MIN_MAX_ROUNDS,
    SEVERITY_MATCH_SETS,
    _default_state,
    _extract_ticket_keys,
    _format_loop_summary,
    _is_stalled,
    _sanitize_loaded_state,
    _str_list,
    _utc_iso,
    build_resumed_loop_state,
    scan_resumable_loop_states,
)
from nostromo_hq.collectors.tickets import collect_tickets_overview
from nostromo_hq.config import DashboardSettings
from nostromo_hq.models import StandaloneAgentRun

logger = logging.getLogger(__name__)

AuditRunnerFn = Callable[[str, Path, int], tuple[int, str]]
FixDispatcherFn = Callable[[str, str, list[str]], dict[str, Any]]
TicketPollerFn = Callable[[str, list[str]], dict[str, str]]


@dataclass(frozen=True)
class AuditLoopConfig:
    """Domain parameterization for a bounded autonomous Audit <-> Fix loop manager."""

    loops_dir_attr: str
    error_cls: type[AuditError]
    cli_resolver: Callable[[], str]
    report_filename: str
    agent_type: str
    agent_label: str
    run_id_prefix: str
    thread_prefix: str
    ticket_noun: str
    cli_name: str
    audit_noun: str
    loop_label: str
    sanitize_loop_label: str
    manager_factory: Callable[[DashboardSettings], Any]


def merge_standalone_runs(
    audit_runs: list[StandaloneAgentRun],
    loop_runs: list[StandaloneAgentRun],
    *extra_runs: list[StandaloneAgentRun],
) -> list[StandaloneAgentRun]:
    """Merge standalone auditor and loop runs, deduplicated per (agent_type, project)."""
    by_key = {(r.agent_type, r.project.lower()): r.model_copy() for r in audit_runs}
    for group in (loop_runs, *extra_runs):
        for run in group:
            key = (run.agent_type, run.project.lower())
            existing = by_key.get(key)
            merged = run.model_copy()
            if existing is not None and merged.pid is None and existing.pid is not None:
                merged.pid = existing.pid
            by_key[key] = merged
    return sorted(by_key.values(), key=lambda item: (item.agent_type, item.project))


def validate_loop_controls(
    target_severity: str,
    max_rounds: int,
    error_cls: type[AuditError],
) -> tuple[str, int]:
    """Validate target_severity and max_rounds inputs for loop start."""
    sev = str(target_severity or "").strip().lower()
    if sev not in SEVERITY_MATCH_SETS:
        raise error_cls(400, f"Invalid target_severity {target_severity!r}.")
    if type(max_rounds) is not int or not (MIN_MAX_ROUNDS <= max_rounds <= MAX_MAX_ROUNDS):
        raise error_cls(400, "max_rounds must be an integer between 1 and 5.")
    return sev, max_rounds


class _BaseAuditLoopManager:
    """Shared bounded per-project Audit <-> Fix autonomous feedback loop manager."""

    LOOP_CONFIG: AuditLoopConfig

    def __init__(
        self,
        settings: DashboardSettings,
        *,
        audit_manager: Any | None = None,
        crew_manager: Any | None = None,
        audit_runner: AuditRunnerFn | None = None,
        fix_dispatcher: FixDispatcherFn | None = None,
        ticket_poller: TicketPollerFn | None = None,
        poll_interval_sec: float = DEFAULT_POLL_INTERVAL_SEC,
    ) -> None:
        self._settings = settings
        self._audit_manager = audit_manager
        self._crew_manager = crew_manager
        self._audit_runner = audit_runner
        self._fix_dispatcher = fix_dispatcher
        self._ticket_poller = ticket_poller
        self._poll_interval_sec = max(0.005, float(poll_interval_sec))
        self._lock = threading.Lock()
        self._states: dict[str, dict[str, Any]] = {}
        self._stop_events: dict[str, threading.Event] = {}
        self._active_tokens: dict[str, str] = {}

    @property
    def _loops_dir(self) -> Path:
        return Path(getattr(self._settings, self.LOOP_CONFIG.loops_dir_attr))

    def _resolve_project(self, project_name: str) -> Path:
        return resolve_project_dir(
            self._settings.workspace_dir,
            project_name,
            self.LOOP_CONFIG.error_cls,
        )

    def _state_file_path(self, project: str) -> Path:
        cfg = self.LOOP_CONFIG
        loops_dir = self._loops_dir
        if loops_dir.is_symlink():
            raise cfg.error_cls(400, f"Refusing symlinked {cfg.audit_noun} loops directory.")
        resolved_dir = loops_dir.resolve()
        candidate = loops_dir / f"{project}.json"
        if candidate.is_symlink():
            raise cfg.error_cls(400, f"Refusing symlinked loop state for '{project}'.")
        if candidate.resolve().parent != resolved_dir:
            raise cfg.error_cls(400, f"Invalid {cfg.audit_noun} loop state path.")
        return candidate

    def _persist_locked(self, project: str, state: dict[str, Any]) -> None:
        loops_dir = self._loops_dir
        if loops_dir.is_symlink():
            return
        loops_dir.mkdir(parents=True, exist_ok=True)
        target = self._state_file_path(project)
        payload = json.dumps(state, indent=2, sort_keys=True) + "\n"
        tmp_path: Path | None = None
        try:
            with tempfile.NamedTemporaryFile(
                "w",
                encoding="utf-8",
                dir=str(loops_dir),
                prefix=f".{project}.",
                suffix=".tmp",
                delete=False,
            ) as tmp:
                tmp_path = Path(tmp.name)
                tmp.write(payload)
                tmp.flush()
                os.fsync(tmp.fileno())
            if target.is_symlink():
                raise self.LOOP_CONFIG.error_cls(400, f"Refusing symlinked state for '{project}'.")
            os.replace(tmp_path, target)
            tmp_path = None
        finally:
            if tmp_path is not None:
                tmp_path.unlink(missing_ok=True)

    def _get_or_load_locked(self, project: str) -> dict[str, Any]:
        if project in self._states:
            return self._states[project]
        if self._loops_dir.exists():
            path = self._state_file_path(project)
            if path.is_file():
                try:
                    raw = json.loads(path.read_text(encoding="utf-8"))
                    state, recovered = _sanitize_loaded_state(
                        project,
                        raw,
                        loop_label=self.LOOP_CONFIG.sanitize_loop_label,
                    )
                except Exception as exc:
                    logger.warning(
                        "Ignoring corrupt %s state for %s: %s",
                        self.LOOP_CONFIG.loop_label,
                        project,
                        exc,
                    )
                    state, recovered = _default_state(project), False
                self._states[project] = state
                if recovered:
                    with contextlib.suppress(OSError):
                        self._persist_locked(project, state)
                return state
        self._states[project] = _default_state(project)
        return self._states[project]

    def _finish_locked(self, proj: str, state: dict[str, Any], phase: str, **kw: Any) -> None:
        now = _utc_iso()
        state.update(
            running=False,
            phase=phase,
            active_ticket_keys=[],
            resume_on_restart=False,
            finished_at=now,
            updated_at=now,
        )
        if "stop_requested" in kw:
            state["stop_requested"] = kw["stop_requested"]
        if "friction" in kw or phase == "clean":
            state["friction_summary"] = kw.get("friction")
        if "error" in kw or phase == "clean":
            state["last_error"] = kw.get("error")
        self._active_tokens.pop(proj, None)
        self._persist_locked(proj, state)

    def is_running(self, project_name: str) -> bool:
        try:
            proj = self._resolve_project(project_name).name
        except AuditError:
            return False
        with self._lock:
            st = self._states.get(proj)
            return bool(st and st.get("running") and proj in self._active_tokens)

    def list_active_runs(self) -> list[StandaloneAgentRun]:
        cfg = self.LOOP_CONFIG
        with self._lock:
            runs = [
                StandaloneAgentRun(
                    run_id=f"{cfg.run_id_prefix}:{proj}",
                    agent_type=cfg.agent_type,
                    agent_label=cfg.agent_label,
                    project=proj,
                    status="running",
                    started_at=st.get("started_at"),
                    source="ui",
                    summary=_format_loop_summary(st),
                )
                for proj, st in self._states.items()
                if st.get("running") and proj in self._active_tokens
            ]
        return sorted(runs, key=lambda item: (item.agent_type, item.project))

    def get_status(self, project_name: str) -> dict[str, Any]:
        proj = self._resolve_project(project_name).name
        with self._lock:
            return copy.deepcopy(self._get_or_load_locked(proj))

    def start_loop(
        self,
        project_name: str,
        *,
        target_severity: str = DEFAULT_TARGET_SEVERITY,
        max_rounds: int = DEFAULT_MAX_ROUNDS,
        stop_on_no_progress: bool = True,
        cross_check: bool = False,
    ) -> dict[str, Any]:
        cfg = self.LOOP_CONFIG
        project_dir = self._resolve_project(project_name)
        proj = project_dir.name
        sev, rounds = validate_loop_controls(target_severity, max_rounds, cfg.error_cls)

        mgr = self._audit_manager
        if self._audit_runner is None and not (mgr and mgr._command_runner):
            cfg.cli_resolver()
        if mgr and mgr.get_status(proj).get("running"):
            raise cfg.error_cls(
                409, f"A standalone {cfg.audit_noun} audit is already running for '{proj}'."
            )

        with self._lock:
            existing = self._get_or_load_locked(proj)
            if existing.get("running") and proj in self._active_tokens:
                raise cfg.error_cls(409, f"A {cfg.loop_label} is already running for '{proj}'.")
            now, token, stop_ev = _utc_iso(), uuid.uuid4().hex, threading.Event()
            state = _default_state(
                proj, sev, rounds, bool(stop_on_no_progress), cross_check is True
            )
            state.update(running=True, round=1, phase="auditing", started_at=now, updated_at=now)
            self._states[proj] = state
            self._stop_events[proj] = stop_ev
            self._active_tokens[proj] = token
            self._persist_locked(proj, state)
            snapshot = copy.deepcopy(state)

        threading.Thread(
            target=self._run_loop_worker,
            args=(proj, project_dir, token, stop_ev),
            daemon=True,
            name=f"{cfg.thread_prefix}-{proj}",
        ).start()
        return snapshot

    def stop_loop(self, project_name: str) -> dict[str, Any]:
        proj = self._resolve_project(project_name).name
        with self._lock:
            state = self._get_or_load_locked(proj)
            if (ev := self._stop_events.get(proj)) is not None:
                ev.set()
            if state.get("running"):
                self._finish_locked(proj, state, "stopped", stop_requested=True)
            return copy.deepcopy(state)

    def shutdown(self, *, preserve_for_resume: bool = False) -> None:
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

    def resume_interrupted_loops(self) -> list[str]:
        """Auto-resume loops preserved across a graceful nostromo-hq server restart."""
        cfg = self.LOOP_CONFIG
        resumed: list[str] = []
        candidates = scan_resumable_loop_states(self._loops_dir)
        for project_name, raw in candidates:
            try:
                project_dir = self._resolve_project(project_name)
                proj = project_dir.name
            except AuditError:
                continue

            state = build_resumed_loop_state(proj, raw)
            round_num, max_rounds, phase = (
                int(state["round"]),
                int(state["max_rounds"]),
                str(state["phase"]),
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

            logger.info(
                "Auto-resuming %s for %s at round %d/%d (%s)",
                cfg.loop_label,
                proj,
                round_num,
                max_rounds,
                phase,
            )
            threading.Thread(
                target=self._run_loop_worker,
                args=(proj, project_dir, token, stop_ev, phase),
                daemon=True,
                name=f"{cfg.thread_prefix}-{proj}",
            ).start()
            resumed.append(proj)
        return resumed

    def _mutate(self, proj: str, token: str, **updates: Any) -> bool:
        with self._lock:
            st = self._states.get(proj)
            if self._active_tokens.get(proj) != token or st is None or st.get("stop_requested"):
                return False
            if "append_history" in updates:
                st["history"].append(updates.pop("append_history"))
            if "round_tickets" in updates and st["history"]:
                st["history"][-1]["ticket_keys"] = list(updates.pop("round_tickets"))
            st.update(updates)
            st["updated_at"] = _utc_iso()
            self._persist_locked(proj, st)
            return True

    def _finalize(self, proj: str, token: str, phase: str, **kw: Any) -> None:
        with self._lock:
            st = self._states.get(proj)
            if self._active_tokens.get(proj) == token and st is not None:
                self._finish_locked(proj, st, phase, **kw)

    def _loop_cross_check(self, proj: str) -> bool:
        """Return True when this loop run requested the Round-1 3-model cross-check."""
        with self._lock:
            state = self._states.get(proj) or {}
            return state.get("cross_check") is True

    def _execute_audit(self, proj: str, project_dir: Path, round_num: int) -> tuple[int, str]:
        cfg = self.LOOP_CONFIG
        if self._audit_runner is not None:
            return self._audit_runner(proj, project_dir, round_num)
        extra_args: list[str] = []
        if round_num == 1 and cfg.audit_noun == "security" and self._loop_cross_check(proj):
            extra_args.append("--cross-check")
        if round_num >= 2:
            extra_args.extend(["--round", str(round_num)])
            if cfg.audit_noun == "refactor":
                extra_args.append("--verify-only")
        if self._audit_manager and self._audit_manager._command_runner:
            return self._audit_manager._command_runner(
                [cfg.cli_name, str(project_dir), *extra_args], project_dir
            )
        proc = subprocess.run(
            [cfg.cli_resolver(), str(project_dir), *extra_args],
            cwd=str(project_dir),
            capture_output=True,
            text=True,
            check=False,
        )
        if proc.returncode != 0:
            tail = (proc.stderr or proc.stdout or "").strip().splitlines()
            return proc.returncode, tail[-1][:240] if tail else f"Audit exited {proc.returncode}."
        return 0, ""

    def _read_audit_report(self, project_dir: Path) -> str:
        cfg = self.LOOP_CONFIG
        if (project_dir / ".agent-board").is_symlink():
            raise cfg.error_cls(400, "Refusing to read symlinked .agent-board directory.")
        report_file = project_dir / ".agent-board" / cfg.report_filename
        if not report_file.is_file() or report_file.is_symlink():
            raise cfg.error_cls(404, f"Missing {cfg.report_filename} for '{project_dir.name}'.")
        resolved = report_file.resolve()
        if not resolved.is_relative_to(project_dir.resolve()):
            raise cfg.error_cls(
                400, f"{cfg.audit_noun.capitalize()} audit report path escapes project directory."
            )
        text, _ = read_bounded_text(resolved, _MAX_REPORT_BYTES)
        return text

    def _dispatch_fixes(self, proj: str, sev: str, finding_ids: list[str]) -> list[str]:
        if self._fix_dispatcher is not None:
            res = self._fix_dispatcher(proj, sev, list(finding_ids))
        else:
            mgr = self._audit_manager or self.LOOP_CONFIG.manager_factory(self._settings)
            res = mgr.create_fix_tickets(
                proj,
                finding_ids=list(finding_ids),
                start_crew=True,
                crew_manager=self._crew_manager,
            )
        return _extract_ticket_keys(res)

    def _wait_for_tickets(
        self, proj: str, token: str, ticket_keys: list[str], stop_ev: threading.Event
    ) -> bool:
        last_rem = list(ticket_keys)
        while not stop_ev.is_set():
            if self._ticket_poller is not None:
                raw_map = self._ticket_poller(proj, list(ticket_keys))
            else:
                ov = collect_tickets_overview(self._settings)
                raw_map = (
                    {k: "in_progress" for k in ticket_keys}
                    if ov.status != "ok"
                    else {
                        str(t.ticket_key).upper(): str(t.status or "")
                        for t in ov.tickets
                        if t.ticket_key
                    }
                )
            statuses = {str(k).upper(): str(v or "").strip().lower() for k, v in raw_map.items()}
            rem = [k for k in ticket_keys if statuses.get(k.upper(), "") in ACTIVE_TICKET_STATUSES]
            if rem != last_rem:
                last_rem = list(rem)
                if not self._mutate(proj, token, active_ticket_keys=rem):
                    return False
            if not rem:
                return True
            stop_ev.wait(timeout=self._poll_interval_sec)
        return False

    def _resume_previous_round(
        self,
        proj: str,
        token: str,
        sev: str,
        start_round: int,
        existing_history: list[dict[str, Any]],
        resumed_tickets: list[str],
        resume_phase: str | None,
        stop_ev: threading.Event,
    ) -> tuple[bool, int]:
        """Finish an interrupted waiting_crews or fixing round before entering the main loop."""
        if resume_phase == "waiting_crews" and resumed_tickets:
            if not self._wait_for_tickets(proj, token, resumed_tickets, stop_ev):
                return False, start_round
            return True, start_round + 1

        if resume_phase != "fixing" or not existing_history:
            return True, start_round

        last_entry = existing_history[-1]
        if int(last_entry.get("round") or 0) != start_round:
            return True, start_round

        tkeys = _str_list(last_entry.get("ticket_keys"), strip=True)
        if tkeys:
            if not self._wait_for_tickets(proj, token, tkeys, stop_ev):
                return False, start_round
            return True, start_round + 1

        match_ids = _str_list(last_entry.get("finding_ids"))
        if not match_ids:
            return True, start_round
        if not self._dispatch_and_wait_round(
            proj,
            token,
            start_round,
            sev,
            match_ids,
            stop_ev,
            enter_fixing=False,
        ):
            return False, start_round
        return True, start_round + 1

    def _run_audit_round(
        self,
        proj: str,
        project_dir: Path,
        token: str,
        round_num: int,
        allowed: frozenset[str],
        max_rounds: int,
        stop_no_prog: bool,
        prev_ids: list[str],
        stop_ev: threading.Event,
    ) -> list[str] | None:
        """Execute one audit pass, record history, and return matching IDs or None if finalized."""
        if stop_ev.is_set() or not self._mutate(
            proj, token, round=round_num, phase="auditing", active_ticket_keys=[]
        ):
            return None

        code, err = self._execute_audit(proj, project_dir, round_num)
        if stop_ev.is_set():
            return None
        if code != 0:
            msg = (err or "").strip()[:240] or f"Audit failed on Round {round_num} (exit {code})."
            self._finalize(proj, token, "failed", friction=msg, error=msg)
            return None

        findings, counts = parse_audit_findings(self._read_audit_report(project_dir))
        match_ids = [str(f["id"]) for f in findings if f["severity"] in allowed]
        n_match = len(match_ids)
        entry = {
            "round": round_num,
            "counts": dict(counts),
            "matching_count": n_match,
            "finding_ids": list(match_ids),
            "ticket_keys": [],
        }
        if not self._mutate(proj, token, append_history=entry):
            return None

        if n_match == 0:
            self._finalize(proj, token, "clean")
            return None

        noun = "finding" if n_match == 1 else "findings"
        if stop_no_prog and prev_ids and _is_stalled(prev_ids, match_ids):
            msg = (
                f"Stalled on Round {round_num}: {n_match} matching {noun} "
                f"unchanged from Round {round_num - 1}."
            )
            self._finalize(proj, token, "stalled", friction=msg)
            return None

        if round_num >= max_rounds:
            rnoun = "round" if max_rounds == 1 else "rounds"
            msg = f"Reached max {max_rounds} {rnoun} with {n_match} matching {noun} remaining."
            self._finalize(proj, token, "max_rounds_reached", friction=msg)
            return None

        return match_ids

    def _dispatch_and_wait_round(
        self,
        proj: str,
        token: str,
        round_num: int,
        sev: str,
        match_ids: list[str],
        stop_ev: threading.Event,
        *,
        enter_fixing: bool = True,
    ) -> bool:
        """Dispatch fix tickets for a round and wait until all active tickets settle."""
        if enter_fixing and not self._mutate(proj, token, phase="fixing"):
            return False
        tkeys = self._dispatch_fixes(proj, sev, match_ids)
        if stop_ev.is_set():
            return False
        if not tkeys:
            msg = (
                f"Fix dispatch on Round {round_num} produced no "
                f"{self.LOOP_CONFIG.ticket_noun} tickets."
            )
            self._finalize(proj, token, "failed", friction=msg, error=msg)
            return False
        ok = self._mutate(
            proj,
            token,
            round_tickets=tkeys,
            active_ticket_keys=tkeys,
            phase="waiting_crews",
        )
        return bool(ok and self._wait_for_tickets(proj, token, tkeys, stop_ev))

    def _run_loop_worker(
        self,
        proj: str,
        project_dir: Path,
        token: str,
        stop_ev: threading.Event,
        resume_phase: str | None = None,
    ) -> None:
        with self._lock:
            st = self._states.get(proj)
            if not st or self._active_tokens.get(proj) != token:
                return
            sev, max_rounds = str(st["target_severity"]), int(st["max_rounds"])
            stop_no_prog = bool(st.get("stop_on_no_progress", True))
            start_round = max(1, int(st.get("round") or 1))
            existing_history = copy.deepcopy(st.get("history") or [])
            resumed_tickets = list(st.get("active_ticket_keys") or [])

        allowed = SEVERITY_MATCH_SETS[sev]
        prev_ids = _str_list(existing_history[-1].get("finding_ids")) if existing_history else []

        try:
            should_continue, start_round = self._resume_previous_round(
                proj,
                token,
                sev,
                start_round,
                existing_history,
                resumed_tickets,
                resume_phase,
                stop_ev,
            )
            if not should_continue:
                return

            for round_num in range(start_round, max_rounds + 1):
                match_ids = self._run_audit_round(
                    proj,
                    project_dir,
                    token,
                    round_num,
                    allowed,
                    max_rounds,
                    stop_no_prog,
                    prev_ids,
                    stop_ev,
                )
                if match_ids is None:
                    return
                prev_ids = list(match_ids)
                if not self._dispatch_and_wait_round(
                    proj, token, round_num, sev, match_ids, stop_ev
                ):
                    return

            if not stop_ev.is_set():
                rnoun = "round" if max_rounds == 1 else "rounds"
                msg = f"Reached max {max_rounds} {rnoun}."
                self._finalize(proj, token, "max_rounds_reached", friction=msg)
        except Exception as exc:
            label = self.LOOP_CONFIG.loop_label.capitalize()
            logger.exception("%s worker failed for %s", label, proj)
            msg = str(exc)[:240] or f"{label} encountered an unexpected error."
            self._finalize(proj, token, "failed", friction=msg, error=msg)
        finally:
            self._finalize(
                proj,
                token,
                "stopped",
                friction=f"{self.LOOP_CONFIG.loop_label.capitalize()} exited unexpectedly.",
            )

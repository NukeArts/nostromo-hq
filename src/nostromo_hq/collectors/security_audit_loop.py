"""Bounded autonomous Security Audit <-> Fix feedback loop state machine."""

from __future__ import annotations

import contextlib
import copy
import json
import logging
import os
import re
import subprocess
import tempfile
import threading
import uuid
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from nostromo_hq.collectors._loop_resume import scan_resumable_loop_states
from nostromo_hq.collectors.security_audit import (
    _MAX_REPORT_BYTES,
    SecurityAuditError,
    SecurityAuditManager,
    _report_path,
    _resolve_audit_cli,
    _resolve_project_dir,
    parse_audit_findings,
)
from nostromo_hq.collectors.tickets import collect_tickets_overview
from nostromo_hq.config import DashboardSettings
from nostromo_hq.models import StandaloneAgentRun

logger = logging.getLogger(__name__)

DEFAULT_TARGET_SEVERITY = "medium"
DEFAULT_MAX_ROUNDS = 3
MIN_MAX_ROUNDS = 1
MAX_MAX_ROUNDS = 5
DEFAULT_POLL_INTERVAL_SEC = 3.0

SEVERITY_MATCH_SETS: dict[str, frozenset[str]] = {
    "high": frozenset({"critical", "high"}),
    "medium": frozenset({"critical", "high", "medium"}),
    "low": frozenset({"critical", "high", "medium", "low"}),
}
NON_TERMINAL_PHASES = frozenset({"auditing", "fixing", "waiting_crews"})
VALID_PHASES = NON_TERMINAL_PHASES | frozenset(
    {"idle", "clean", "stopped", "stalled", "max_rounds_reached", "failed"}
)
ACTIVE_TICKET_STATUSES = frozenset({"open", "in_progress", "in_review"})
_COUNT_KEYS = ("critical", "high", "medium", "low", "info", "total")
_POS_ID_RE = re.compile(r"^[CHMLI]\d{2}-([0-9a-f]{8})$")

AuditRunnerFn = Callable[[str, Path, int], tuple[int, str]]
FixDispatcherFn = Callable[[str, str, list[str]], dict[str, Any]]
TicketPollerFn = Callable[[str, list[str]], dict[str, str]]


def _utc_iso() -> str:
    return datetime.now(UTC).isoformat().replace("+00:00", "Z")


def _default_state(
    project: str,
    target_severity: str = DEFAULT_TARGET_SEVERITY,
    max_rounds: int = DEFAULT_MAX_ROUNDS,
    stop_on_no_progress: bool = True,
) -> dict[str, Any]:
    return {
        "project": project,
        "running": False,
        "round": 0,
        "phase": "idle",
        "target_severity": target_severity,
        "max_rounds": max_rounds,
        "stop_on_no_progress": stop_on_no_progress,
        "history": [],
        "active_ticket_keys": [],
        "stop_requested": False,
        "friction_summary": None,
        "started_at": None,
        "updated_at": None,
        "finished_at": None,
        "last_error": None,
    }


def _validate_controls(target_severity: str, max_rounds: int) -> tuple[str, int]:
    sev = str(target_severity or "").strip().lower()
    if sev not in SEVERITY_MATCH_SETS:
        raise SecurityAuditError(400, f"Invalid target_severity {target_severity!r}.")
    if type(max_rounds) is not int or not (MIN_MAX_ROUNDS <= max_rounds <= MAX_MAX_ROUNDS):
        raise SecurityAuditError(400, "max_rounds must be an integer between 1 and 5.")
    return sev, max_rounds


def _is_stalled(prev_ids: list[str], curr_ids: list[str]) -> bool:
    if not prev_ids or not curr_ids:
        return False
    if set(prev_ids) == set(curr_ids):
        return True
    if len(prev_ids) != len(curr_ids):
        return False
    sig = lambda fid: f"{fid[0]}-{m.group(1)}" if (m := _POS_ID_RE.match(fid)) else fid  # noqa: E731
    return sorted(sig(x) for x in prev_ids) == sorted(sig(x) for x in curr_ids)


def _extract_ticket_keys(result: Any) -> list[str]:
    raw: list[str] = []
    if isinstance(result, dict):
        raw.extend(str(k).strip() for k in (result.get("ticket_keys") or []) if str(k).strip())
        for item in result.get("items") or []:
            if isinstance(item, dict) and item.get("ticket_key"):
                raw.append(str(item["ticket_key"]).strip())
    elif isinstance(result, list):
        raw.extend(str(k).strip() for k in result if str(k).strip())
    return list({k.upper(): k for k in raw}.values())


def _str_list(val: Any, *, strip: bool = False) -> list[str]:
    if not isinstance(val, list):
        return []
    return (
        [x.strip() for x in val if isinstance(x, str) and x.strip()]
        if strip
        else [x for x in val if isinstance(x, str)]
    )


def _safe_int(val: Any, default: int = 0, *, minimum: int = 0) -> int:
    if isinstance(val, bool) or val is None:
        return default
    try:
        num = val if isinstance(val, int) else int(val.strip()) if isinstance(val, str) else None
    except ValueError:
        return default
    return num if num is not None and num >= minimum else default


def _format_loop_summary(state: dict[str, Any]) -> str:
    rnd = _safe_int(state.get("round"), 1, minimum=1)
    max_r = _safe_int(state.get("max_rounds"), DEFAULT_MAX_ROUNDS, minimum=1)
    phase = str(state.get("phase") or "auditing")
    if phase == "auditing":
        return f"Cycle {rnd}/{max_r} · {'Re-auditing' if rnd > 1 else 'Auditing'}"
    if phase == "fixing":
        return f"Cycle {rnd}/{max_r} · Dispatching fixes"
    if phase == "waiting_crews":
        n = len(state.get("active_ticket_keys") or [])
        suffix = f" ({n} {'ticket' if n == 1 else 'tickets'})" if n > 0 else ""
        return f"Cycle {rnd}/{max_r} · Fixing{suffix}"
    return f"Cycle {rnd}/{max_r}"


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


def _sanitize_loaded_state(project: str, raw: Any) -> tuple[dict[str, Any], bool]:
    if not isinstance(raw, dict):
        return _default_state(project), False
    base = _default_state(project)
    sev = str(raw.get("target_severity") or DEFAULT_TARGET_SEVERITY).strip().lower()
    if sev in SEVERITY_MATCH_SETS:
        base["target_severity"] = sev
    rmax, rnum = raw.get("max_rounds"), raw.get("round")
    if type(rmax) is int and MIN_MAX_ROUNDS <= rmax <= MAX_MAX_ROUNDS:
        base["max_rounds"] = rmax
    if type(rnum) is int and rnum >= 0:
        base["round"] = rnum
    base["stop_on_no_progress"] = bool(raw.get("stop_on_no_progress", True))
    rphase = str(raw.get("phase") or "idle").strip().lower()
    if rphase in VALID_PHASES:
        base["phase"] = rphase

    if isinstance(raw.get("history"), list):
        hist: list[dict[str, Any]] = []
        for item in raw["history"]:
            if not isinstance(item, dict):
                continue
            cnts = item.get("counts") if isinstance(item.get("counts"), dict) else {}
            hist.append(
                {
                    "round": _safe_int(item.get("round"), len(hist) + 1, minimum=1),
                    "counts": {k: _safe_int(cnts.get(k), 0) for k in _COUNT_KEYS},
                    "matching_count": _safe_int(item.get("matching_count"), 0),
                    "finding_ids": _str_list(item.get("finding_ids")),
                    "ticket_keys": _str_list(item.get("ticket_keys")),
                }
            )
        base["history"] = hist

    base["active_ticket_keys"] = _str_list(raw.get("active_ticket_keys"), strip=True)
    for key in ("started_at", "updated_at", "finished_at", "friction_summary", "last_error"):
        val = raw.get(key)
        base[key] = val if isinstance(val, str) and val.strip() else None
    base["stop_requested"] = bool(raw.get("stop_requested", False))

    if bool(raw.get("running", False)) or base["phase"] in NON_TERMINAL_PHASES:
        now = _utc_iso()
        phase = "stopped" if base["phase"] in (NON_TERMINAL_PHASES | {"idle"}) else base["phase"]
        msg = (
            base["friction_summary"]
            or "Previous hardening loop was interrupted by a server restart."
        )
        base.update(
            running=False,
            phase=phase,
            stop_requested=False,
            active_ticket_keys=[],
            finished_at=base["finished_at"] or base["updated_at"] or now,
            updated_at=now,
            friction_summary=msg,
        )
        return base, True
    return base, False


class SecurityAuditLoopManager:
    """Manage bounded per-project Security Audit <-> Fix feedback loops."""

    def __init__(
        self,
        settings: DashboardSettings,
        *,
        security_audit_manager: SecurityAuditManager | None = None,
        crew_manager: Any | None = None,
        audit_runner: AuditRunnerFn | None = None,
        fix_dispatcher: FixDispatcherFn | None = None,
        ticket_poller: TicketPollerFn | None = None,
        poll_interval_sec: float = DEFAULT_POLL_INTERVAL_SEC,
    ) -> None:
        self._settings = settings
        self._security_audit_manager = security_audit_manager
        self._crew_manager = crew_manager
        self._audit_runner = audit_runner
        self._fix_dispatcher = fix_dispatcher
        self._ticket_poller = ticket_poller
        self._poll_interval_sec = max(0.005, float(poll_interval_sec))
        self._lock = threading.Lock()
        self._states: dict[str, dict[str, Any]] = {}
        self._stop_events: dict[str, threading.Event] = {}
        self._active_tokens: dict[str, str] = {}

    def _state_file_path(self, project: str) -> Path:
        loops_dir = self._settings.security_loops_dir
        if loops_dir.is_symlink():
            raise SecurityAuditError(400, "Refusing symlinked security loops directory.")
        resolved_dir = loops_dir.resolve()
        candidate = loops_dir / f"{project}.json"
        if candidate.is_symlink():
            raise SecurityAuditError(400, f"Refusing symlinked loop state for '{project}'.")
        if candidate.resolve().parent != resolved_dir:
            raise SecurityAuditError(400, "Invalid security loop state path.")
        return candidate

    def _persist_locked(self, project: str, state: dict[str, Any]) -> None:
        loops_dir = self._settings.security_loops_dir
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
                raise SecurityAuditError(400, f"Refusing symlinked state for '{project}'.")
            os.replace(tmp_path, target)
            tmp_path = None
        finally:
            if tmp_path is not None:
                tmp_path.unlink(missing_ok=True)

    def _get_or_load_locked(self, project: str) -> dict[str, Any]:
        if project in self._states:
            return self._states[project]
        if self._settings.security_loops_dir.exists():
            path = self._state_file_path(project)
            if path.is_file():
                try:
                    raw = json.loads(path.read_text(encoding="utf-8"))
                    state, recovered = _sanitize_loaded_state(project, raw)
                except Exception as exc:
                    logger.warning("Ignoring corrupt loop state for %s: %s", project, exc)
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
            proj = _resolve_project_dir(self._settings.workspace_dir, project_name).name
        except SecurityAuditError:
            return False
        with self._lock:
            st = self._states.get(proj)
            return bool(st and st.get("running") and proj in self._active_tokens)

    def list_active_runs(self) -> list[StandaloneAgentRun]:
        with self._lock:
            runs = [
                StandaloneAgentRun(
                    run_id=f"security-harden-loop:{proj}",
                    agent_type="security-auditor",
                    agent_label="Security Harden Loop",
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
        proj = _resolve_project_dir(self._settings.workspace_dir, project_name).name
        with self._lock:
            return copy.deepcopy(self._get_or_load_locked(proj))

    def start_loop(
        self,
        project_name: str,
        *,
        target_severity: str = DEFAULT_TARGET_SEVERITY,
        max_rounds: int = DEFAULT_MAX_ROUNDS,
        stop_on_no_progress: bool = True,
    ) -> dict[str, Any]:
        project_dir = _resolve_project_dir(self._settings.workspace_dir, project_name)
        proj = project_dir.name
        sev, rounds = _validate_controls(target_severity, max_rounds)

        sam = self._security_audit_manager
        if self._audit_runner is None and not (sam and sam._command_runner):
            _resolve_audit_cli()
        if sam and sam.get_status(proj).get("running"):
            raise SecurityAuditError(
                409, f"A standalone security audit is already running for '{proj}'."
            )

        with self._lock:
            existing = self._get_or_load_locked(proj)
            if existing.get("running") and proj in self._active_tokens:
                raise SecurityAuditError(
                    409, f"A security harden loop is already running for '{proj}'."
                )
            now, token, stop_ev = _utc_iso(), uuid.uuid4().hex, threading.Event()
            state = _default_state(proj, sev, rounds, bool(stop_on_no_progress))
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
            name=f"sec-harden-loop-{proj}",
        ).start()
        return snapshot

    def stop_loop(self, project_name: str) -> dict[str, Any]:
        proj = _resolve_project_dir(self._settings.workspace_dir, project_name).name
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
        resumed: list[str] = []
        candidates = scan_resumable_loop_states(self._settings.security_loops_dir)
        for project_name, raw in candidates:
            try:
                project_dir = _resolve_project_dir(self._settings.workspace_dir, project_name)
                proj = project_dir.name
            except SecurityAuditError:
                continue

            sev = str(raw.get("target_severity") or DEFAULT_TARGET_SEVERITY).strip().lower()
            if sev not in SEVERITY_MATCH_SETS:
                sev = DEFAULT_TARGET_SEVERITY
            max_rounds = min(
                MAX_MAX_ROUNDS,
                _safe_int(raw.get("max_rounds"), DEFAULT_MAX_ROUNDS, minimum=1),
            )
            round_num = min(max_rounds, _safe_int(raw.get("round"), 1, minimum=1))
            phase = str(raw.get("phase") or "auditing").strip().lower()
            state = _default_state(
                proj, sev, max_rounds, bool(raw.get("stop_on_no_progress", True))
            )
            raw_history = raw.get("history")
            if isinstance(raw_history, list):
                state["history"] = [
                    {
                        "round": _safe_int(item.get("round"), idx + 1, minimum=1),
                        "counts": dict(item.get("counts") or {}),
                        "matching_count": _safe_int(item.get("matching_count"), 0),
                        "finding_ids": _str_list(item.get("finding_ids")),
                        "ticket_keys": _str_list(item.get("ticket_keys")),
                    }
                    for idx, item in enumerate(raw_history)
                    if isinstance(item, dict)
                ]
            active_tickets = _str_list(raw.get("active_ticket_keys"), strip=True)
            now = _utc_iso()
            state.update(
                running=True,
                round=round_num,
                phase=phase,
                active_ticket_keys=active_tickets,
                started_at=raw.get("started_at") or now,
                updated_at=now,
                finished_at=None,
                stop_requested=False,
                resume_on_restart=False,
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
                "Auto-resuming security harden loop for %s at round %d/%d (%s)",
                proj,
                round_num,
                max_rounds,
                phase,
            )
            threading.Thread(
                target=self._run_loop_worker,
                args=(proj, project_dir, token, stop_ev, phase),
                daemon=True,
                name=f"sec-harden-loop-{proj}",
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

    def _execute_audit(self, proj: str, project_dir: Path, round_num: int) -> tuple[int, str]:
        if self._audit_runner is not None:
            return self._audit_runner(proj, project_dir, round_num)
        if self._security_audit_manager and self._security_audit_manager._command_runner:
            return self._security_audit_manager._command_runner(
                ["nostromo-security-audit", str(project_dir)], project_dir
            )
        proc = subprocess.run(
            [_resolve_audit_cli(), str(project_dir)],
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
        if (project_dir / ".agent-board").is_symlink():
            raise SecurityAuditError(400, "Refusing to read symlinked .agent-board directory.")
        report_file = _report_path(project_dir)
        if not report_file.is_file() or report_file.is_symlink():
            raise SecurityAuditError(404, f"Missing SECURITY_AUDIT.md for '{project_dir.name}'.")
        resolved = report_file.resolve()
        if not resolved.is_relative_to(project_dir.resolve()):
            raise SecurityAuditError(400, "Security audit report path escapes project directory.")
        return resolved.read_bytes()[:_MAX_REPORT_BYTES].decode("utf-8", errors="replace")

    def _dispatch_fixes(self, proj: str, sev: str, finding_ids: list[str]) -> list[str]:
        if self._fix_dispatcher is not None:
            res = self._fix_dispatcher(proj, sev, list(finding_ids))
        else:
            mgr = self._security_audit_manager or SecurityAuditManager(self._settings)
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
        prev_ids: list[str] = []
        if existing_history:
            prev_ids = _str_list(existing_history[-1].get("finding_ids"))

        try:
            if resume_phase == "waiting_crews" and resumed_tickets:
                if not self._wait_for_tickets(proj, token, resumed_tickets, stop_ev):
                    return
                start_round += 1
            elif resume_phase == "fixing" and existing_history:
                last_entry = existing_history[-1]
                if int(last_entry.get("round") or 0) == start_round:
                    tkeys = _str_list(last_entry.get("ticket_keys"), strip=True)
                    if not tkeys:
                        match_ids = _str_list(last_entry.get("finding_ids"))
                        if match_ids:
                            tkeys = self._dispatch_fixes(proj, sev, match_ids)
                            if stop_ev.is_set():
                                return
                            if not tkeys:
                                msg = (
                                    f"Fix dispatch on Round {start_round} "
                                    "produced no remediation tickets."
                                )
                                self._finalize(proj, token, "failed", friction=msg, error=msg)
                                return
                            if not self._mutate(
                                proj,
                                token,
                                round_tickets=tkeys,
                                active_ticket_keys=tkeys,
                                phase="waiting_crews",
                            ):
                                return
                    if tkeys:
                        if not self._wait_for_tickets(proj, token, tkeys, stop_ev):
                            return
                        start_round += 1

            for r in range(start_round, max_rounds + 1):
                if stop_ev.is_set() or not self._mutate(
                    proj, token, round=r, phase="auditing", active_ticket_keys=[]
                ):
                    return
                code, err = self._execute_audit(proj, project_dir, r)
                if stop_ev.is_set():
                    return
                if code != 0:
                    msg = (err or "").strip()[:240] or f"Audit failed on Round {r} (exit {code})."
                    self._finalize(proj, token, "failed", friction=msg, error=msg)
                    return

                findings, counts = parse_audit_findings(self._read_audit_report(project_dir))
                match_ids = [str(f["id"]) for f in findings if f["severity"] in allowed]
                n_match = len(match_ids)
                entry = {
                    "round": r,
                    "counts": dict(counts),
                    "matching_count": n_match,
                    "finding_ids": list(match_ids),
                    "ticket_keys": [],
                }
                if not self._mutate(proj, token, append_history=entry):
                    return
                if n_match == 0:
                    self._finalize(proj, token, "clean")
                    return
                noun = "finding" if n_match == 1 else "findings"
                if stop_no_prog and prev_ids and _is_stalled(prev_ids, match_ids):
                    msg = (
                        f"Stalled on Round {r}: {n_match} matching {noun} "
                        f"unchanged from Round {r - 1}."
                    )
                    self._finalize(proj, token, "stalled", friction=msg)
                    return
                if r >= max_rounds:
                    rnoun = "round" if max_rounds == 1 else "rounds"
                    msg = (
                        f"Reached max {max_rounds} {rnoun} with "
                        f"{n_match} matching {noun} remaining."
                    )
                    self._finalize(proj, token, "max_rounds_reached", friction=msg)
                    return

                prev_ids = list(match_ids)
                if not self._mutate(proj, token, phase="fixing"):
                    return
                tkeys = self._dispatch_fixes(proj, sev, match_ids)
                if stop_ev.is_set():
                    return
                if not tkeys:
                    msg = f"Fix dispatch on Round {r} produced no remediation tickets."
                    self._finalize(proj, token, "failed", friction=msg, error=msg)
                    return
                ok = self._mutate(
                    proj,
                    token,
                    round_tickets=tkeys,
                    active_ticket_keys=tkeys,
                    phase="waiting_crews",
                )
                if not ok or not self._wait_for_tickets(proj, token, tkeys, stop_ev):
                    return
        except Exception as exc:
            logger.exception("Security harden loop worker failed for %s", proj)
            msg = str(exc)[:240] or "Security harden loop encountered an unexpected error."
            self._finalize(proj, token, "failed", friction=msg, error=msg)

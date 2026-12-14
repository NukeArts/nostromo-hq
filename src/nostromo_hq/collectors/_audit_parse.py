"""Markdown report parsing for standalone audit pipelines."""

from __future__ import annotations

import hashlib
import re
from typing import Any

_FINDING_HEADING_RE = re.compile(
    r"^####\s+\[(?P<severity>CRITICAL|HIGH|MEDIUM|LOW|INFORMATIONAL|INFO)\]\s+(?P<title>.+?)\s*$",
    re.IGNORECASE,
)
_ANY_SECTION_HEADING_RE = re.compile(r"^#{2,4}\s+")
_META_BULLET_RE = re.compile(r"^-\s+\*\*(?P<key>[^*:]+?):?\*\*:?\s*(?P<val>.*)$")

_SEVERITY_ORDER: dict[str, int] = {
    "critical": 0,
    "high": 1,
    "medium": 2,
    "low": 3,
    "info": 4,
}


def _normalize_severity(raw: str) -> str:
    low = raw.strip().lower()
    if low == "informational":
        return "info"
    if low in _SEVERITY_ORDER:
        return low
    return "info"


def _normalize_match_text(text: str) -> str:
    return re.sub(r"\s+", " ", text.replace("`", "").strip().lower())


def parse_audit_findings(markdown_text: str) -> tuple[list[dict[str, Any]], dict[str, int]]:
    """Parse structured `#### [SEVERITY] Title` findings from an audit report."""
    counts: dict[str, int] = {
        "critical": 0,
        "high": 0,
        "medium": 0,
        "low": 0,
        "info": 0,
        "total": 0,
    }
    if not markdown_text.strip():
        return [], counts

    lines = markdown_text.splitlines()
    findings: list[dict[str, Any]] = []
    idx = 0
    total_lines = len(lines)

    while idx < total_lines:
        match = _FINDING_HEADING_RE.match(lines[idx])
        if not match:
            idx += 1
            continue

        severity = _normalize_severity(match.group("severity"))
        title = match.group("title").strip()
        start_line = idx + 1
        idx += 1

        body_lines: list[str] = []
        in_fence = False
        while idx < total_lines:
            line = lines[idx]
            stripped = line.strip()
            if stripped.startswith("```"):
                in_fence = not in_fence
            elif not in_fence and _ANY_SECTION_HEADING_RE.match(line):
                break
            body_lines.append(line)
            idx += 1

        while body_lines and (not body_lines[-1].strip() or body_lines[-1].strip() == "---"):
            body_lines.pop()

        location = ""
        category = ""
        root_cause = ""
        impact = ""
        for raw_line in body_lines:
            meta = _META_BULLET_RE.match(raw_line.strip())
            if not meta:
                continue
            key = meta.group("key").strip().lower()
            val = meta.group("val").strip()
            if key == "location" and not location:
                location = val
            elif key == "category" and not category:
                category = val
            elif key == "root cause" and not root_cause:
                root_cause = val
            elif key.startswith("impact") and not impact:
                impact = val

        order_idx = len(findings) + 1
        digest = hashlib.sha1(f"{severity}:{_normalize_match_text(title)}".encode()).hexdigest()[:8]
        finding_id = f"{severity[:1].upper()}{order_idx:02d}-{digest}"

        counts[severity] = counts.get(severity, 0) + 1
        counts["total"] += 1

        findings.append(
            {
                "id": finding_id,
                "index": order_idx,
                "severity": severity,
                "title": title,
                "location": location,
                "category": category,
                "root_cause": root_cause,
                "impact": impact,
                "line": start_line,
                "body_markdown": "\n".join(body_lines).strip(),
                "existing_ticket_id": None,
                "existing_ticket_status": None,
            }
        )

    return findings, counts

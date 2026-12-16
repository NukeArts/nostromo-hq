"""OSV.dev polyglot query builder, CVSS/severity extractor, and HTTPS citation builder."""

from __future__ import annotations

import math
import re
from typing import Any
from urllib.parse import quote

from nostromo_hq.collectors.cve_http import classify_citation
from nostromo_hq.collectors.dependencies_parsers import (
    is_concrete_version,
    oci_tag_from_digest_pin,
)
from nostromo_hq.models.cve_researcher import (
    CveFinding,
    CveSeverity,
    CveSeverityCounts,
    CveSourceCitation,
)
from nostromo_hq.models.dependencies import DependencyEcosystem, DependencyPackage

OSV_ECOSYSTEM_MAP: dict[DependencyEcosystem, str | None] = {
    "pypi": "PyPI",
    "npm": "npm",
    "go": "Go",
    "crates": "crates.io",
    "maven": "Maven",
    "containers": None,  # Handled via OCI PURL heuristic when concrete
    "cdn": "npm",  # CDN JS libraries (jsdelivr/unpkg/cdnjs) map to npm packages
}

SEVERITY_RANK: dict[CveSeverity, int] = {
    "critical": 0,
    "high": 1,
    "medium": 2,
    "low": 3,
    "unknown": 4,
}

VULN_ID_SAFE_RE = re.compile(r"^[A-Za-z0-9._-]+$")
_RANGE_PREFIX_RE = re.compile(r"^(?:>=|<=|>|<|~=|~|\^|!=)")
_EXACT_VERSION_RE = re.compile(r"^===?\s*")
_SEMVER_EXTRACT_RE = re.compile(r"^v?(\d+\.\d+(?:\.\d+)?(?:[-+][A-Za-z0-9._-]+)?)")
_CVSS3_METRICS_RE = re.compile(r"CVSS:3\.[01]/(.+)")


def clean_query_version(ecosystem: DependencyEcosystem, raw_version: str) -> str | None:
    """Return a clean concrete pinned version suitable for OSV queries, or None if unpinned."""
    cleaned = _EXACT_VERSION_RE.sub("", (raw_version or "").strip())
    if ecosystem == "containers":
        cleaned = oci_tag_from_digest_pin(cleaned) or cleaned
    if not cleaned or not is_concrete_version(cleaned, ecosystem):
        return None
    if "://" in cleaned or "@" in cleaned or "/" in cleaned:
        return None
    if _RANGE_PREFIX_RE.match(cleaned) or "," in cleaned or " " in cleaned:
        return None
    low = cleaned.lower()
    if low in {"latest", "stable", "main", "master", "edge", "lts"}:
        return None
    if ecosystem == "go":
        return cleaned if cleaned.startswith("v") else f"v{cleaned}"
    if ecosystem == "cdn":
        match = _SEMVER_EXTRACT_RE.match(cleaned)
        return match.group(1) if match else cleaned
    return cleaned


def build_osv_query(pkg: DependencyPackage, version: str) -> dict[str, Any] | None:
    """Build an OSV.dev querybatch item for any supported TKT-0142 ecosystem."""
    clean_ver = clean_query_version(pkg.ecosystem, version)
    if clean_ver is None:
        return None

    osv_eco = OSV_ECOSYSTEM_MAP.get(pkg.ecosystem)
    if osv_eco is not None:
        pkg_name = pkg.name.strip()
        if pkg.ecosystem == "cdn":
            pkg_name = re.sub(r"(?:\.min)?\.(?:m?js|css)$", "", pkg_name, flags=re.I)
            if not pkg_name or ("/" in pkg_name and not pkg_name.startswith("@")):
                pkg_name = pkg_name.split("/")[-1]
        if not pkg_name:
            return None
        return {
            "version": clean_ver,
            "package": {"name": pkg_name, "ecosystem": osv_eco},
        }

    if pkg.ecosystem == "containers":
        image = pkg.normalized_name.split("/")[-1]
        if image in {"alpine", "debian", "ubuntu", "python", "node", "nginx", "postgres", "redis"}:
            ver_match = _SEMVER_EXTRACT_RE.match(clean_ver)
            if ver_match and pkg.purl:
                return {"package": {"purl": f"pkg:oci/{image}@{ver_match.group(1)}"}}
    return None


def _cvss3_base_score(vector: str) -> float | None:
    """Compute approximate CVSS v3.0/3.1 base score from a CVSS vector string."""
    match = _CVSS3_METRICS_RE.search(vector or "")
    if not match:
        return None
    metrics: dict[str, str] = {}
    for part in match.group(1).split("/"):
        if ":" in part:
            k, v = part.split(":", 1)
            metrics[k] = v
    try:
        av = {"N": 0.85, "A": 0.62, "L": 0.55, "P": 0.2}[metrics["AV"]]
        ac = {"L": 0.77, "H": 0.44}[metrics["AC"]]
        scope_changed = metrics["S"] == "C"
        pr_map = (
            {"N": 0.85, "L": 0.68, "H": 0.50}
            if scope_changed
            else {"N": 0.85, "L": 0.62, "H": 0.27}
        )
        pr = pr_map[metrics["PR"]]
        ui = {"N": 0.85, "R": 0.62}[metrics["UI"]]
        c = {"H": 0.56, "L": 0.22, "N": 0.0}[metrics["C"]]
        i = {"H": 0.56, "L": 0.22, "N": 0.0}[metrics["I"]]
        a = {"H": 0.56, "L": 0.22, "N": 0.0}[metrics["A"]]
    except KeyError:
        return None

    iss = 1.0 - ((1.0 - c) * (1.0 - i) * (1.0 - a))
    if iss <= 0:
        return 0.0
    impact = 7.52 * (iss - 0.029) - 3.25 * ((iss - 0.02) ** 15) if scope_changed else 6.42 * iss
    exploitability = 8.22 * av * ac * pr * ui
    raw = (
        min(1.08 * (impact + exploitability), 10.0)
        if scope_changed
        else min(impact + exploitability, 10.0)
    )
    return math.ceil(raw * 10.0) / 10.0


def _score_to_severity(score: float) -> CveSeverity:
    if score >= 9.0:
        return "critical"
    if score >= 7.0:
        return "high"
    if score >= 4.0:
        return "medium"
    if score > 0.0:
        return "low"
    return "unknown"


def extract_severity(vuln: dict[str, Any]) -> tuple[CveSeverity, float | None]:
    """Extract normalized (severity, cvss_score) from an OSV vulnerability object."""
    best_score: float | None = None
    for sev_entry in vuln.get("severity") or []:
        if not isinstance(sev_entry, dict):
            continue
        score_raw = str(sev_entry.get("score") or "").strip()
        if not score_raw:
            continue
        numeric: float | None = None
        try:
            numeric = float(score_raw)
        except ValueError:
            numeric = _cvss3_base_score(score_raw)
        if (
            numeric is not None
            and 0.0 <= numeric <= 10.0
            and (best_score is None or numeric > best_score)
        ):
            best_score = round(numeric, 1)

    if best_score is not None:
        return _score_to_severity(best_score), best_score

    db_spec = vuln.get("database_specific")
    if isinstance(db_spec, dict):
        raw_sev = str(db_spec.get("severity") or "").strip().lower()
        if raw_sev == "moderate":
            return "medium", None
        if raw_sev in SEVERITY_RANK:
            return raw_sev, None  # type: ignore[return-value]

    for aff in vuln.get("affected") or []:
        if not isinstance(aff, dict):
            continue
        eco_spec = aff.get("ecosystem_specific")
        if isinstance(eco_spec, dict):
            raw_sev = str(eco_spec.get("severity") or "").strip().lower()
            if raw_sev == "moderate":
                return "medium", None
            if raw_sev in SEVERITY_RANK:
                return raw_sev, None  # type: ignore[return-value]

    return "unknown", None


def extract_fixed_version(
    vuln: dict[str, Any],
    *,
    package_name: str,
    ecosystem: DependencyEcosystem,
) -> str | None:
    """Extract the earliest/recommended fixed version from OSV affected ranges."""
    target_norm = package_name.strip().lower()
    osv_eco = (OSV_ECOSYSTEM_MAP.get(ecosystem) or "").lower()
    fallback_fix: str | None = None

    for aff in vuln.get("affected") or []:
        if not isinstance(aff, dict):
            continue
        aff_pkg = aff.get("package") if isinstance(aff.get("package"), dict) else {}
        aff_name = str(aff_pkg.get("name") or "").strip().lower()
        aff_eco = str(aff_pkg.get("ecosystem") or "").strip().lower()
        is_exact_match = (not aff_name or aff_name == target_norm) and (
            not osv_eco or not aff_eco or aff_eco == osv_eco
        )
        for rng in aff.get("ranges") or []:
            if not isinstance(rng, dict):
                continue
            for event in rng.get("events") or []:
                if isinstance(event, dict) and event.get("fixed"):
                    fixed = str(event["fixed"]).strip()
                    if fixed:
                        if is_exact_match:
                            return fixed
                        if fallback_fix is None:
                            fallback_fix = fixed
    return fallback_fix


def build_finding_citations(
    vuln: dict[str, Any],
    *,
    vuln_id: str,
    aliases: list[str],
    fetched_at: str,
) -> list[CveSourceCitation]:
    """Build deduplicated, strictly validated https:// source citations for a finding."""
    citations: list[CveSourceCitation] = []
    seen_urls: set[str] = set()

    def _add(raw_url: str, *, ref_type: str = "", label_hint: str | None = None) -> None:
        cit = classify_citation(
            raw_url,
            ref_type=ref_type,
            label_hint=label_hint,
            fetched_at=fetched_at,
        )
        if cit is None or cit.url in seen_urls:
            return
        seen_urls.add(cit.url)
        citations.append(cit)

    safe_id = quote(vuln_id, safe="._-")
    _add(f"https://osv.dev/vulnerability/{safe_id}", ref_type="ADVISORY", label_hint="OSV.dev")

    for candidate in (vuln_id, *aliases):
        upper = candidate.upper()
        if upper.startswith("GHSA-") and VULN_ID_SAFE_RE.match(candidate):
            _add(
                f"https://github.com/advisories/{candidate}",
                ref_type="ADVISORY",
                label_hint="GHSA",
            )
        elif upper.startswith("CVE-") and VULN_ID_SAFE_RE.match(candidate):
            _add(
                f"https://nvd.nist.gov/vuln/detail/{upper}",
                ref_type="ADVISORY",
                label_hint="NVD",
            )

    for ref in vuln.get("references") or []:
        if len(citations) >= 6:
            break
        if not isinstance(ref, dict):
            continue
        raw_url = ref.get("url")
        ref_type = str(ref.get("type") or "")
        if isinstance(raw_url, str):
            _add(raw_url, ref_type=ref_type)

    return citations


def count_severities(findings: list[CveFinding]) -> CveSeverityCounts:
    """Aggregate finding counts grouped by normalized severity."""
    counts = CveSeverityCounts(total=len(findings))
    for item in findings:
        if item.severity == "critical":
            counts.critical += 1
        elif item.severity == "high":
            counts.high += 1
        elif item.severity == "medium":
            counts.medium += 1
        elif item.severity == "low":
            counts.low += 1
        else:
            counts.unknown += 1
    return counts

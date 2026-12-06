"""Canonical, versioned records for the bounded Discovery pilot.

This module validates data at the boundary. It does not crawl, call models, or
interpret a CV. Raw evidence is referenced by hash and never rewritten here.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Mapping
from urllib.parse import urlparse


SCHEMA_VERSION = "discovery.v1"
RUN_STATUSES = frozenset({"COMPLETED", "PARTIAL", "FAILED", "CANCELLED", "INTERRUPTED"})
ASSESSMENT_STATUSES = frozenset({"ASSESSED", "INSUFFICIENT_DATA"})

REQUIRED_FIELDS = {
    "source": (
        "source_id", "source_type", "organization", "country_region", "url",
        "discovery_method", "source_status", "trust_status", "first_seen_at",
        "last_checked_at", "provenance_refs",
    ),
    "opportunity": (
        "opportunity_id", "organization", "title", "opportunity_type",
        "location", "description", "canonical_apply_url", "posting_status",
        "deadline_at", "first_seen_at", "last_checked_at", "discovery_status",
    ),
    "opportunity_source": (
        "opportunity_id", "source_id", "source_role", "is_canonical",
        "observed_at", "evidence_ref",
    ),
    "assessment": (
        "assessment_id", "opportunity_id", "cv_version", "jd_version",
        "rubric_id", "fit_score", "assessment_status", "core_fit", "branch_fit",
        "domain_fit", "evidence_strength", "mandatory_requirements", "gaps",
        "unknowns", "blocking_reasons", "source_trust", "posting_status",
        "eligibility_status",
    ),
    "daily_run_summary": (
        "run_id", "run_status", "started_at", "finished_at", "sources_seen",
        "new_sources", "source_rechecks", "source_checks_succeeded",
        "source_checks_failed", "source_check_success_rate",
        "opportunities_extracted", "opportunities_verified", "duplicates_detected",
        "closed_or_stale", "insufficient_data", "shortlisted", "packages_created",
        "blocked_tasks", "user_decisions_required", "model_usage",
        "estimated_cost", "checkpoint_status",
    ),
}


def _datetime(value: Any, field: str, *, optional: bool = False) -> None:
    if value is None and optional:
        return
    if not isinstance(value, str):
        raise ValueError(f"{field} must be an ISO 8601 timestamp")
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ValueError(f"{field} must be an ISO 8601 timestamp") from exc
    if parsed.tzinfo is None:
        raise ValueError(f"{field} must include a timezone")


def _url(value: Any, field: str, *, optional: bool = False) -> None:
    if value is None and optional:
        return
    if not isinstance(value, str) or urlparse(value).scheme not in {"http", "https"} or not urlparse(value).netloc:
        raise ValueError(f"{field} must be an absolute HTTP(S) URL")


def validate_record(kind: str, record: Mapping[str, Any]) -> dict[str, Any]:
    """Return a defensive copy or raise on a broken canonical contract."""
    if kind not in REQUIRED_FIELDS:
        raise ValueError(f"Unknown record kind: {kind}")
    missing = set(REQUIRED_FIELDS[kind]) - set(record)
    if missing:
        raise ValueError(f"{kind} missing fields: {', '.join(sorted(missing))}")
    result = dict(record)
    if result.get("schema_version") != SCHEMA_VERSION:
        raise ValueError(f"{kind} requires schema_version={SCHEMA_VERSION}")
    for field in REQUIRED_FIELDS[kind]:
        if result[field] == "N/A":
            raise ValueError(f"{field}: use null when not applicable")
    id_fields = {
        "source": ("source_id",),
        "opportunity": ("opportunity_id",),
        "opportunity_source": ("opportunity_id", "source_id"),
        "assessment": ("assessment_id", "opportunity_id"),
        "daily_run_summary": ("run_id",),
    }
    for field in id_fields[kind]:
        if not isinstance(result[field], str) or not result[field].strip():
            raise ValueError(f"{field} must be a non-empty ID")
    if kind == "source":
        _url(result["url"], "url")
        _datetime(result["first_seen_at"], "first_seen_at")
        _datetime(result["last_checked_at"], "last_checked_at", optional=True)
        if not isinstance(result["provenance_refs"], list) or not result["provenance_refs"]:
            raise ValueError("source needs at least one provenance ref")
    elif kind == "opportunity":
        _url(result["canonical_apply_url"], "canonical_apply_url", optional=True)
        for field in ("deadline_at", "last_checked_at"):
            _datetime(result[field], field, optional=True)
        _datetime(result["first_seen_at"], "first_seen_at")
    elif kind == "opportunity_source":
        if not isinstance(result["is_canonical"], bool):
            raise ValueError("is_canonical must be boolean")
        _datetime(result["observed_at"], "observed_at")
        if not result["evidence_ref"]:
            raise ValueError("evidence_ref is required")
    elif kind == "assessment":
        if result["assessment_status"] not in ASSESSMENT_STATUSES:
            raise ValueError("invalid assessment_status")
        score = result["fit_score"]
        if result["assessment_status"] == "INSUFFICIENT_DATA" and score is not None:
            raise ValueError("INSUFFICIENT_DATA requires null fit_score")
        if score is not None and (isinstance(score, bool) or not isinstance(score, (int, float)) or not 0 <= score <= 100):
            raise ValueError("fit_score must be null or 0..100")
        for field in ("mandatory_requirements", "gaps", "unknowns", "blocking_reasons"):
            if not isinstance(result[field], list):
                raise ValueError(f"{field} must be a list")
        if result["cv_version"] is None and score is not None:
            raise ValueError("scored assessment requires cv_version")
        if result["jd_version"] is None and score is not None:
            raise ValueError("scored assessment requires jd_version")
        if result["rubric_id"] is None and score is not None:
            raise ValueError("scored assessment requires rubric_id")
    else:
        if result["run_status"] not in RUN_STATUSES:
            raise ValueError("invalid run_status")
        _datetime(result["started_at"], "started_at")
        _datetime(result["finished_at"], "finished_at", optional=True)
        if result["run_status"] == "COMPLETED" and result["finished_at"] is None:
            raise ValueError("completed run requires finished_at")
        count_fields = (
            "sources_seen", "new_sources", "source_rechecks", "source_checks_succeeded",
            "source_checks_failed", "opportunities_extracted", "opportunities_verified",
            "duplicates_detected", "closed_or_stale", "insufficient_data", "shortlisted",
            "packages_created", "blocked_tasks", "user_decisions_required",
        )
        for field in count_fields:
            value = result[field]
            if isinstance(value, bool) or not isinstance(value, int) or value < 0:
                raise ValueError(f"{field} must be a non-negative integer")
        checks = result["source_checks_succeeded"] + result["source_checks_failed"]
        expected = result["source_checks_succeeded"] / checks if checks else None
        if result["source_check_success_rate"] != expected:
            raise ValueError("source_check_success_rate does not match check counts")
        if result["estimated_cost"] is not None and (not isinstance(result["estimated_cost"], (int, float)) or result["estimated_cost"] < 0):
            raise ValueError("estimated_cost must be null or non-negative")
    return result

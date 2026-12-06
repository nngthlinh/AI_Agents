"""Task inputs and outputs for the three offline Discovery roles."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from typing import Any, Iterable
from urllib.parse import urldefrag

from .canonical_discovery import SCHEMA_VERSION, validate_record
from .posting_extraction import extract_postings


@dataclass(frozen=True)
class VerifiedObservation:
    source_id: str
    organization: str
    trust_status: str
    evidence_ref: str
    opportunities: list[dict[str, Any]]
    snapshot_html: str | None


@dataclass(frozen=True)
class ScoutResult:
    sources: list[dict[str, Any]]
    verified: list[VerifiedObservation]
    checks: int


@dataclass(frozen=True)
class MatchingInput:
    opportunity: dict[str, Any]
    human_assessment: dict[str, Any] | None
    source_trust: str
    evidence_ref: str


@dataclass(frozen=True)
class CuratorResult:
    matching_inputs: list[MatchingInput]
    links: list[dict[str, Any]]
    duplicate_audit: list[dict[str, Any]]
    extracted: int


def _digest(*parts: str) -> str:
    raw = "\x1f".join(parts).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def _key(value: str | None) -> str:
    return " ".join((value or "").casefold().split())


def _id(prefix: str, *parts: str) -> str:
    return f"{prefix}_{_digest(*parts)[:24]}"


def scout_sources(candidates: Iterable[dict[str, Any]], observed_at: str) -> ScoutResult:
    """Bind fixture verification to canonical sources and pass on verified captures."""
    source_rows: dict[str, dict[str, Any]] = {}
    verified: list[VerifiedObservation] = []
    checks = 0
    for candidate in candidates:
        checks += 1
        verification = candidate["verification"]
        url = urldefrag(verification.get("resolved_url") or candidate["url"]).url
        source_id = _id("src", url)
        previous = source_rows.get(source_id)
        source = validate_record("source", {
            "schema_version": SCHEMA_VERSION,
            "source_id": source_id,
            "source_type": candidate["source_type"],
            "organization": candidate["organization"],
            "country_region": candidate.get("country_region"),
            "url": url,
            "discovery_method": candidate["discovery_method"],
            "source_status": verification["source_status"],
            "trust_status": verification["trust_status"],
            "first_seen_at": previous["first_seen_at"] if previous else candidate.get("first_seen_at", observed_at),
            "last_checked_at": observed_at,
            "provenance_refs": list(dict.fromkeys([
                *(previous["provenance_refs"] if previous else []), verification["evidence_ref"],
            ])),
            "observed_urls": list(dict.fromkeys([
                *(previous["observed_urls"] if previous else []), candidate["url"],
            ])),
        })
        if previous and previous["url"] != url:
            raise ValueError("source ID collision")
        source_rows[source_id] = source
        if verification["source_status"] == "VERIFIED":
            verified.append(VerifiedObservation(
                source_id, candidate["organization"], verification["trust_status"],
                verification["evidence_ref"], candidate.get("opportunities", []),
                candidate["snapshot_html"] if "snapshot_html" in candidate else None,
            ))
    return ScoutResult(list(source_rows.values()), verified, checks)


def curate_opportunities(
    observations: Iterable[VerifiedObservation], observed_at: str,
) -> CuratorResult:
    """Extract canonical postings and preserve source links and duplicate evidence."""
    links: list[dict[str, Any]] = []
    seen_links: set[tuple[str, str, str]] = set()
    matching_inputs: list[MatchingInput] = []
    duplicate_audit: list[dict[str, Any]] = []
    seen_fingerprints: dict[str, str] = {}
    extracted = 0
    for observation in observations:
        source_id = observation.source_id
        items = observation.opportunities
        if observation.snapshot_html is not None:
            items = extract_postings(observation.snapshot_html, observation.evidence_ref)
        for item in items:
            extracted += 1
            evidence_ref = item["evidence_ref"]
            description = item.get("description")
            jd_version = _digest(description) if description else None
            fingerprint = _digest(
                _key(item.get("organization") or observation.organization),
                _key(item["title"]), _key(item.get("professor")),
                _key(item.get("lab")), _key(description) if description else evidence_ref,
            )
            team = item.get("team")
            team_key = _key(team)
            if team_key:
                # Keep the existing identity for records without a team.
                fingerprint = _digest(fingerprint, team_key)
            # Routes can be case-sensitive and carry meaningful query parameters.
            # Keep legacy identity when no route was observed; never rewrite history.
            apply_route = (item.get("canonical_apply_url") or "").strip()
            if apply_route:
                fingerprint = _digest(fingerprint, "apply_route", apply_route)
            existing_id = seen_fingerprints.get(fingerprint)
            opportunity_id = existing_id or _id("opp", fingerprint)
            if existing_id:
                duplicate_audit.append({
                    "opportunity_id": existing_id,
                    "source_id": source_id,
                    "evidence_ref": evidence_ref,
                    "reason": (
                        "exact organization/title/professor/lab/team/JD match" if team_key
                        else "exact organization/title/professor/lab/JD match"
                    ),
                    "apply_route": apply_route or None,
                    "observed_at": observed_at,
                })
            else:
                seen_fingerprints[fingerprint] = opportunity_id
                opportunity = validate_record("opportunity", {
                    "schema_version": SCHEMA_VERSION,
                    "opportunity_id": opportunity_id,
                    "organization": item.get("organization") or observation.organization,
                    "title": item["title"],
                    "opportunity_type": item["opportunity_type"],
                    "location": item.get("location"),
                    "description": description,
                    "canonical_apply_url": item.get("canonical_apply_url"),
                    "posting_status": item["posting_status"],
                    "deadline_at": item.get("deadline_at"),
                    "raw_deadline": item.get("raw_deadline"),
                    "first_seen_at": observed_at,
                    "last_checked_at": observed_at,
                    "discovery_status": "EXTRACTED",
                    "professor": item.get("professor"),
                    "lab": item.get("lab"),
                    "jd_version": jd_version,
                    **({"team": team} if team_key else {}),
                })
                matching_inputs.append(MatchingInput(
                    opportunity, item.get("human_assessment"), observation.trust_status,
                    evidence_ref,
                ))
            link = validate_record("opportunity_source", {
                "schema_version": SCHEMA_VERSION,
                "opportunity_id": opportunity_id,
                "source_id": source_id,
                "source_role": item.get("source_role", "POSTING"),
                "is_canonical": not existing_id,
                "observed_at": observed_at,
                "evidence_ref": evidence_ref,
            })
            link_key = (opportunity_id, source_id, evidence_ref)
            if link_key not in seen_links:
                seen_links.add(link_key)
                links.append(link)
    return CuratorResult(matching_inputs, links, duplicate_audit, extracted)


def assess_opportunity(matching: MatchingInput) -> dict[str, Any]:
    """Record the supplied assessment or return INSUFFICIENT_DATA with reasons."""
    opportunity = matching.opportunity
    opportunity_id = opportunity["opportunity_id"]
    score_input = matching.human_assessment
    missing = [field for field in ("description", "deadline_at") if not opportunity[field]]
    if score_input is None:
        missing.append("human_assessment")
    else:
        missing.extend(field for field in ("cv_version", "rubric_id", "fit_score")
                       if score_input.get(field) is None)
    score = score_input.get("fit_score") if score_input and not missing else None
    status = "INSUFFICIENT_DATA" if missing else "ASSESSED"
    blockers = list(score_input.get("blocking_reasons", [])) if score_input else []
    if opportunity["posting_status"] != "OPEN":
        blockers.append("posting_not_open")
    return validate_record("assessment", {
        "schema_version": SCHEMA_VERSION,
        "assessment_id": _id("asm", opportunity_id, json.dumps(score_input, sort_keys=True)),
        "opportunity_id": opportunity_id,
        "cv_version": score_input.get("cv_version") if score_input else None,
        "jd_version": opportunity["jd_version"],
        "rubric_id": score_input.get("rubric_id") if score_input else None,
        "fit_score": score,
        "assessment_status": status,
        "core_fit": score_input.get("core_fit") if score_input and not missing else None,
        "branch_fit": score_input.get("branch_fit") if score_input and not missing else None,
        "domain_fit": score_input.get("domain_fit") if score_input and not missing else None,
        "evidence_strength": score_input.get("evidence_strength") if score_input and not missing else None,
        "mandatory_requirements": score_input.get("mandatory_requirements", []) if score_input else [],
        "gaps": score_input.get("gaps", []) if score_input else [],
        "unknowns": missing,
        "blocking_reasons": blockers,
        "source_trust": matching.source_trust,
        "posting_status": opportunity["posting_status"],
        "eligibility_status": score_input.get("eligibility_status") if score_input else None,
    })

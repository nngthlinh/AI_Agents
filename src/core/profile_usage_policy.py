"""Machine-checkable CV usage policy for approved profile versions.

A user decision can restrict a fact to cover/motivation letters, or ban a
phrase outright. Those decisions are stored in ``profile_policies`` on the
profile version:

- ``cv_forbidden_terms``: list of ``{term, forbidden_on, reason, source_fact}``
- ``cv_banned_phrases``: list of ``{phrase, forbidden_on, reason, source_fact}``

This module turns them into a check that any CV/letter draft can be run
against before export. It does not read files or know about surface formats.
"""
from __future__ import annotations

SURFACES = ("cv", "cover_letter", "motivation_letter")
DEFAULT_FORBIDDEN_SURFACES = ("cv",)


def _normalize(value) -> str:
    """Casefold and collapse whitespace so line breaks do not hide a match."""
    return " ".join(str(value).casefold().split())


def _entries(profile):
    policies = (profile or {}).get("profile_policies") or {}
    return (
        policies.get("cv_forbidden_terms") or [],
        policies.get("cv_banned_phrases") or [],
    )


def check_text(profile, text, surface):
    """Return ``{ok, surface, violations}`` for one draft.

    ``violations`` is empty when the draft is clean. Each violation names the
    policy entry, the matched text, and the fact path it protects, so a caller
    can report why the draft was rejected.
    """
    if surface not in SURFACES:
        raise ValueError("surface must be one of: " + ", ".join(SURFACES))
    if not isinstance(text, str):
        raise ValueError("text must be a string")

    normalized_text = _normalize(text)
    terms, phrases = _entries(profile)
    violations = []

    for entry in terms:
        term = _normalize(entry.get("term", ""))
        if not term:
            continue
        if surface not in entry.get("forbidden_on", DEFAULT_FORBIDDEN_SURFACES):
            continue
        if term in normalized_text:
            violations.append({
                "kind": "forbidden_term",
                "match": entry.get("term"),
                "surface": surface,
                "reason": entry.get("reason"),
                "source_fact": entry.get("source_fact"),
            })

    for entry in phrases:
        phrase = _normalize(entry.get("phrase", ""))
        if not phrase:
            continue
        if surface not in entry.get("forbidden_on", SURFACES):
            continue
        if phrase in normalized_text:
            violations.append({
                "kind": "banned_phrase",
                "match": entry.get("phrase"),
                "surface": surface,
                "reason": entry.get("reason"),
                "source_fact": entry.get("source_fact"),
            })

    return {"ok": not violations, "surface": surface, "violations": violations}

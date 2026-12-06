"""Discovery / Source Scout agent with custom seeds, pagination, and bounded detail crawling."""

from __future__ import annotations

from dataclasses import dataclass, field
import hashlib
import http.client
from html.parser import HTMLParser
import json
from pathlib import Path
from typing import Any, Callable, Iterable, Protocol, Sequence
from urllib.parse import urljoin, urlparse
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET

from src.config import DAILY_NEW_TARGET_JOBS, FIRST_DAY_TARGET_JOBS
from src.core.posting_extraction import extract_postings
from .llm_client import ChatCompletionsClient, InvalidModelJsonError, LLMTimeoutError

HttpFetcher = Callable[[str], tuple[int, bytes, str]]

MAX_SAFE_PAGES = 20
MAX_SAFE_DETAIL_LINKS = 50
DEFAULT_DETAIL_HINTS = (
    "/job",
    "/jobs/",
    "/position",
    "/vacanc",
    "/phd",
    "/offer",
    "/posting",
    "/career",
    "/recruit",
)


@dataclass(frozen=True)
class SourceSeed:
    """Definition of a job source connector target."""

    source_id: str
    name: str
    url: str
    connector_type: str  # "json_api" | "rss" | "html" | "fixture"
    region: str = "EU"
    role_scope: str = "PhD & Industry"
    organization: str = ""
    country: str = ""
    max_pages: int = 3
    follow_detail_links: bool = True
    max_detail_links: int = 15
    detail_url_patterns: tuple[str, ...] = ()


@dataclass(frozen=True)
class DiscoveryResult:
    """Output of Discovery / Source Scout before matching."""

    candidates: list[dict[str, Any]]
    target_count: int
    new_verified_count: int
    duplicates_skipped: int
    unverified_skipped: int
    shortfall: int
    shortfall_reported: bool
    sources_checked: list[dict[str, Any]] = field(default_factory=list)


DEFAULT_EU_SEEDS: tuple[SourceSeed, ...] = (
    SourceSeed(
        source_id="euraxess_eu",
        name="EURAXESS EU Research & PhD Portal",
        url="https://euraxess.ec.europa.eu/jobs/search",
        connector_type="html",
        region="EU",
        role_scope="PhD & Research",
    ),
    SourceSeed(
        source_id="academic_transfer_nl",
        name="AcademicTransfer Netherlands",
        url="https://www.academictransfer.com/en/jobs/",
        connector_type="html",
        region="EU (Netherlands)",
        role_scope="PhD & Research",
    ),
    SourceSeed(
        source_id="academic_positions_eu",
        name="AcademicPositions Europe",
        url="https://academicpositions.com/find-jobs",
        connector_type="html",
        region="EU",
        role_scope="PhD & Academic",
    ),
    SourceSeed(
        source_id="eth_zurich_jobs",
        name="ETH Zurich Careers",
        url="https://jobs.ethz.ch/",
        connector_type="html",
        region="EU/CH",
        role_scope="PhD & Engineering",
    ),
    SourceSeed(
        source_id="inria_fr",
        name="Inria Recruitment",
        url="https://jobs.inria.fr/",
        connector_type="html",
        region="EU (France)",
        role_scope="PhD & Research Engineer",
    ),
)


def resolve_seeds_file(output_dir: str | Path) -> Path | None:
    """Locate optional sources_seeds.json under output_dir, state/, or its parent Drive folder."""
    out = Path(output_dir)
    for candidate in (
        out / "sources_seeds.json",
        out / "state" / "sources_seeds.json",
        out.parent / "sources_seeds.json",
    ):
        if candidate.is_file():
            return candidate
    return None


def _parse_seed_dict(raw: dict[str, Any]) -> SourceSeed:
    for req in ("source_id", "name", "url", "connector_type"):
        if not str(raw.get(req) or "").strip():
            raise ValueError(f"Seed entry missing required field: {req}")
    patterns = raw.get("detail_url_patterns") or ()
    if isinstance(patterns, str):
        patterns = (patterns,)
    return SourceSeed(
        source_id=str(raw["source_id"]).strip(),
        name=str(raw["name"]).strip(),
        url=str(raw["url"]).strip(),
        connector_type=str(raw["connector_type"]).strip(),
        region=str(raw.get("region") or "EU"),
        role_scope=str(raw.get("role_scope") or "PhD & Industry"),
        organization=str(raw.get("organization") or ""),
        country=str(raw.get("country") or ""),
        max_pages=max(1, min(MAX_SAFE_PAGES, int(raw.get("max_pages", 3)))),
        follow_detail_links=bool(raw.get("follow_detail_links", True)),
        max_detail_links=max(0, min(MAX_SAFE_DETAIL_LINKS, int(raw.get("max_detail_links", 15)))),
        detail_url_patterns=tuple(str(p) for p in patterns if str(p).strip()),
    )


def load_source_seeds(
    seeds_path: str | Path,
    *,
    defaults: Sequence[SourceSeed] = DEFAULT_EU_SEEDS,
) -> list[SourceSeed]:
    """Load custom SourceSeeds from sources_seeds.json and merge/replace defaults."""
    raw_text = Path(seeds_path).read_text(encoding="utf-8-sig").strip()
    if not raw_text:
        return list(defaults)
    try:
        payload = json.loads(raw_text)
    except json.JSONDecodeError as exc:
        raise ValueError(f"Invalid JSON in sources_seeds file {seeds_path}: {exc}") from exc
    if isinstance(payload, list):
        raw_seeds = payload
        replace_defaults = False
    elif isinstance(payload, dict):
        raw_seeds = payload.get("seeds") or []
        replace_defaults = bool(payload.get("replace_defaults", False))
    else:
        raise ValueError("sources_seeds.json must be a JSON list or {seeds, replace_defaults} object.")

    custom = [_parse_seed_dict(item) for item in raw_seeds]
    if replace_defaults:
        return custom
    by_id = {s.source_id: s for s in defaults}
    for s in custom:
        by_id[s.source_id] = s
    return list(by_id.values())


MAX_HTTP_BODY_BYTES = 2_000_000
BINARY_URL_SUFFIXES = (
    ".pdf", ".zip", ".tar", ".gz", ".doc", ".docx", ".xls", ".xlsx",
    ".ppt", ".pptx", ".png", ".jpg", ".jpeg", ".gif", ".svg", ".mp4", ".mp3",
)


def default_http_fetcher(url: str, timeout: int = 20) -> tuple[int, bytes, str]:
    req = urllib.request.Request(
        url,
        headers={"User-Agent": "AI-Job-Hunter-Scout/2.0"},
        method="GET",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            status = getattr(resp, "status", resp.getcode())
            ctype = resp.headers.get("Content-Type", "")
            return int(status), resp.read(MAX_HTTP_BODY_BYTES), ctype
    except urllib.error.HTTPError as exc:
        return int(exc.code), b"", ""
    except (urllib.error.URLError, TimeoutError, http.client.HTTPException, OSError):
        return 0, b"", ""


class SourceConnector(Protocol):
    seed: SourceSeed

    def fetch_postings(
        self,
        *,
        fetcher: HttpFetcher,
        llm_client: ChatCompletionsClient | None = None,
        model: str | None = None,
    ) -> list[dict[str, Any]]: ...


def _raw_identity_key(item: dict[str, Any]) -> str:
    apply_route = str(
        item.get("application_url") or item.get("canonical_apply_url") or ""
    ).strip()
    parts = [
        str(item.get("organization") or item.get("employer") or "").strip().casefold(),
        str(item.get("title") or "").strip().casefold(),
        str(item.get("professor_or_group") or item.get("professor") or item.get("lab") or "").strip().casefold(),
        str(item.get("team") or "").strip().casefold(),
        apply_route or str(item.get("source_url") or "").strip(),
        hashlib.sha256(str(item.get("description") or "").strip().encode("utf-8")).hexdigest()[:16],
    ]
    return hashlib.sha256("\x1f".join(parts).encode("utf-8")).hexdigest()


def _has_verifiable_fields(item: dict[str, Any]) -> bool:
    title = str(item.get("title") or "").strip()
    source_url = str(item.get("source_url") or "").strip()
    org = str(item.get("organization") or item.get("employer") or "").strip()
    desc = str(item.get("description") or "").strip()
    return bool(title and source_url and org and desc)


class _LinkAndTextParser(HTMLParser):
    """Extract clean readable text plus <link rel=next> and <a href> links."""

    SKIP_TAGS = {"script", "style", "noscript", "svg"}

    def __init__(self):
        super().__init__()
        self._skip_depth = 0
        self._in_anchor = False
        self._current_href: str | None = None
        self._current_rel: str = ""
        self._anchor_text: list[str] = []
        self.text_parts: list[str] = []
        self.next_links: list[str] = []
        self.anchors: list[tuple[str, str, str]] = []  # (href, rel, text)

    def handle_starttag(self, tag, attrs):
        tag_l = tag.lower()
        attr_map = {k.lower(): (v or "") for k, v in attrs}
        if tag_l in self.SKIP_TAGS:
            self._skip_depth += 1
            return
        if tag_l == "link":
            rel = attr_map.get("rel", "").casefold()
            href = attr_map.get("href", "").strip()
            if "next" in rel.split() and href:
                self.next_links.append(href)
        elif tag_l == "a":
            self._in_anchor = True
            self._current_href = attr_map.get("href", "").strip()
            self._current_rel = attr_map.get("rel", "").casefold()
            self._anchor_text = []

    def handle_endtag(self, tag):
        tag_l = tag.lower()
        if tag_l in self.SKIP_TAGS and self._skip_depth > 0:
            self._skip_depth -= 1
            return
        if tag_l == "a" and self._in_anchor:
            text = " ".join(" ".join(self._anchor_text).split())
            if self._current_href:
                self.anchors.append((self._current_href, self._current_rel, text))
                if "next" in self._current_rel.split():
                    self.next_links.append(self._current_href)
            self._in_anchor = False
            self._current_href = None
            self._current_rel = ""
            self._anchor_text = []

    def handle_data(self, data):
        if self._skip_depth > 0:
            return
        self.text_parts.append(data)
        if self._in_anchor:
            self._anchor_text.append(data)


def _parse_html_page(html: str) -> tuple[str, list[str], list[tuple[str, str, str]]]:
    parser = _LinkAndTextParser()
    parser.feed(html)
    parser.close()
    clean_text = " ".join(" ".join(parser.text_parts).split())
    return clean_text, parser.next_links, parser.anchors


def _find_next_page_url(next_links: list[str], anchors: list[tuple[str, str, str]], base_url: str) -> str | None:
    base_host = urlparse(base_url).netloc
    for raw_href in next_links:
        resolved = urljoin(base_url, raw_href)
        if urlparse(resolved).scheme in {"http", "https"} and urlparse(resolved).netloc == base_host:
            return resolved
    for href, rel, text in anchors:
        t_low = text.casefold()
        if "next" in rel.split() or t_low in {"next", "next >", "next page", "»", ">"}:
            resolved = urljoin(base_url, href)
            if urlparse(resolved).scheme in {"http", "https"} and urlparse(resolved).netloc == base_host:
                return resolved
    return None


def _extract_detail_links(
    anchors: list[tuple[str, str, str]],
    base_url: str,
    patterns: tuple[str, ...],
    exclude_urls: set[str],
    limit: int,
) -> list[str]:
    if limit <= 0:
        return []
    base_parsed = urlparse(base_url)
    hints = tuple(p.casefold() for p in patterns) if patterns else DEFAULT_DETAIL_HINTS
    candidates: list[str] = []
    seen: set[str] = set()
    for href, rel, _ in anchors:
        if "next" in rel.split():
            continue
        if href.startswith(("#", "mailto:", "javascript:")):
            continue
        resolved = urljoin(base_url, href).split("#", 1)[0]
        parsed = urlparse(resolved)
        if parsed.scheme not in {"http", "https"} or parsed.netloc != base_parsed.netloc:
            continue
        if parsed.path.casefold().endswith(BINARY_URL_SUFFIXES):
            continue
        if resolved in exclude_urls or resolved in seen or resolved == base_url:
            continue
        low = resolved.casefold()
        if any(hint in low for hint in hints):
            seen.add(resolved)
            candidates.append(resolved)
            if len(candidates) >= limit:
                break
    return candidates


def _chunk_text(text: str, *, chunk_size: int = 16000, overlap: int = 400, max_chunks: int = 3) -> list[str]:
    if not text:
        return []
    if len(text) <= chunk_size:
        return [text]
    chunks: list[str] = []
    start = 0
    while start < len(text) and len(chunks) < max_chunks:
        end = start + chunk_size
        chunks.append(text[start:end])
        if end >= len(text):
            break
        start = max(0, end - overlap)
    return chunks


class JsonApiConnector:
    """Connector for JSON job-board APIs with pagination support."""

    def __init__(self, seed: SourceSeed):
        self.seed = seed

    def fetch_postings(
        self,
        *,
        fetcher: HttpFetcher,
        llm_client: ChatCompletionsClient | None = None,
        model: str | None = None,
    ) -> list[dict[str, Any]]:
        results: list[dict[str, Any]] = []
        visited: set[str] = set()
        next_url: str | None = self.seed.url
        max_pages = max(1, min(MAX_SAFE_PAGES, self.seed.max_pages))

        for _ in range(max_pages):
            if not next_url or next_url in visited:
                break
            visited.add(next_url)
            status, body, _ = fetcher(next_url)
            if not 200 <= status < 300 or not body:
                break
            data = json.loads(body.decode("utf-8"))
            if isinstance(data, list):
                items = data
                raw_next = None
            elif isinstance(data, dict):
                items = data.get("jobs") or data.get("items") or data.get("opportunities") or []
                pagination = data.get("pagination") if isinstance(data.get("pagination"), dict) else {}
                raw_next = data.get("next") or data.get("next_page_url") or pagination.get("next")
            else:
                break

            for raw in items:
                if not isinstance(raw, dict):
                    continue
                results.append({
                    "source_id": self.seed.source_id,
                    "source_name": self.seed.name,
                    "organization": raw.get("organization") or raw.get("employer") or self.seed.organization,
                    "title": raw.get("title", ""),
                    "role_type": raw.get("role_type") or raw.get("opportunity_type") or "PhD / Industry",
                    "tracks": raw.get("tracks") or [],
                    "country": raw.get("country") or raw.get("location") or self.seed.country or self.seed.region,
                    "professor_or_group": raw.get("professor_or_group") or raw.get("professor") or raw.get("lab") or "",
                    "team": raw.get("team") or "",
                    "description": raw.get("description") or "",
                    "source_url": raw.get("source_url") or raw.get("url") or next_url,
                    "application_url": raw.get("application_url") or raw.get("apply_url") or raw.get("source_url") or "",
                    "application_method": raw.get("application_method") or "Online portal",
                    "deadline": raw.get("deadline") or raw.get("deadline_at") or "",
                    "posting_status": raw.get("posting_status") or raw.get("status") or "Đang tuyển",
                    "checked_date": raw.get("checked_date") or "",
                })

            next_url = urljoin(next_url, str(raw_next)) if raw_next else None

        return results


class RssFeedConnector:
    """Connector for RSS/Atom feeds published by universities and labs."""

    def __init__(self, seed: SourceSeed):
        self.seed = seed

    def fetch_postings(
        self,
        *,
        fetcher: HttpFetcher,
        llm_client: ChatCompletionsClient | None = None,
        model: str | None = None,
    ) -> list[dict[str, Any]]:
        status, body, _ = fetcher(self.seed.url)
        if not 200 <= status < 300 or not body:
            return []
        root = ET.fromstring(body.decode("utf-8"))
        results = []
        for item in root.findall(".//item") + root.findall(".//{http://www.w3.org/2005/Atom}entry"):
            title = (item.findtext("title") or item.findtext("{http://www.w3.org/2005/Atom}title") or "").strip()
            link = (item.findtext("link") or "").strip()
            if not link:
                atom_link = item.find("{http://www.w3.org/2005/Atom}link")
                if atom_link is not None:
                    link = (atom_link.attrib.get("href") or "").strip()
            desc = (
                item.findtext("description")
                or item.findtext("{http://www.w3.org/2005/Atom}summary")
                or ""
            ).strip()
            results.append({
                "source_id": self.seed.source_id,
                "source_name": self.seed.name,
                "organization": self.seed.organization or self.seed.name,
                "title": title,
                "role_type": self.seed.role_scope,
                "country": self.seed.country or self.seed.region,
                "description": desc,
                "source_url": link or self.seed.url,
                "application_url": link or self.seed.url,
                "application_method": "Theo link nguồn",
                "posting_status": "Đang tuyển",
            })
        return results


class HtmlPortalConnector:
    """Connector for HTML career portals with pagination, detail-link crawling, and cleaned text."""

    def __init__(self, seed: SourceSeed):
        self.seed = seed

    def _extract_from_html_page(
        self,
        html: str,
        page_url: str,
        *,
        llm_client: ChatCompletionsClient | None,
        model: str | None,
    ) -> list[dict[str, Any]]:
        extracted = extract_postings(html, page_url)
        results: list[dict[str, Any]] = []
        for item in extracted:
            results.append({
                "source_id": self.seed.source_id,
                "source_name": self.seed.name,
                "organization": self.seed.organization or self.seed.name,
                "title": item.get("title", ""),
                "role_type": (
                    item.get("opportunity_type")
                    if item.get("opportunity_type") != "UNKNOWN"
                    else self.seed.role_scope
                ),
                "country": self.seed.country or self.seed.region,
                "description": item.get("description") or "",
                "source_url": page_url,
                "application_url": item.get("canonical_apply_url") or page_url,
                "application_method": "Online portal",
                "deadline": item.get("raw_deadline") or "",
                "posting_status": "Đang tuyển",
            })
        if results or llm_client is None or not model:
            return results

        clean_text, _, _ = _parse_html_page(html)
        if len(clean_text.strip()) < 80:
            return results
        for chunk in _chunk_text(clean_text):
            try:
                parsed, _ = llm_client.complete_json(
                    model=model,
                    messages=[
                        {
                            "role": "system",
                            "content": (
                                "Extract concrete open/closed PhD or industry job postings from cleaned web text. "
                                "Return JSON list of objects with keys: organization, title, role_type, "
                                "country, professor_or_group, description, source_url, application_url, "
                                "application_method, deadline, posting_status. Do not invent jobs. "
                                "If no concrete job postings appear in the text, return []. Return ONLY valid JSON."
                            ),
                        },
                        {"role": "user", "content": f"Source URL: {page_url}\n\n{chunk}"},
                    ],
                )
            except (InvalidModelJsonError, LLMTimeoutError):
                continue
            if isinstance(parsed, list):
                for row in parsed:
                    if isinstance(row, dict):
                        row.setdefault("source_id", self.seed.source_id)
                        row.setdefault("source_name", self.seed.name)
                        row.setdefault("source_url", page_url)
                        results.append(row)
        return results

    def fetch_postings(
        self,
        *,
        fetcher: HttpFetcher,
        llm_client: ChatCompletionsClient | None = None,
        model: str | None = None,
    ) -> list[dict[str, Any]]:
        results: list[dict[str, Any]] = []
        visited_pages: set[str] = set()
        visited_details: set[str] = set()
        page_url: str | None = self.seed.url
        max_pages = max(1, min(MAX_SAFE_PAGES, self.seed.max_pages))
        max_details = max(0, min(MAX_SAFE_DETAIL_LINKS, self.seed.max_detail_links))

        for _ in range(max_pages):
            if not page_url or page_url in visited_pages:
                break
            visited_pages.add(page_url)
            status, body, _ = fetcher(page_url)
            if not 200 <= status < 300 or not body:
                break
            html = body.decode("utf-8", errors="replace")
            _, next_links, anchors = _parse_html_page(html)

            page_items = self._extract_from_html_page(
                html,
                page_url,
                llm_client=llm_client if not self.seed.follow_detail_links else None,
                model=model,
            )
            results.extend(page_items)

            if self.seed.follow_detail_links and max_details > 0:
                detail_urls = _extract_detail_links(
                    anchors,
                    page_url,
                    self.seed.detail_url_patterns,
                    exclude_urls=visited_pages | visited_details,
                    limit=max_details,
                )
                for detail_url in detail_urls:
                    visited_details.add(detail_url)
                    d_status, d_body, d_ctype = fetcher(detail_url)
                    if not 200 <= d_status < 300 or not d_body:
                        continue
                    ctype_low = (d_ctype or "").casefold()
                    if ctype_low and not any(tok in ctype_low for tok in ("html", "text", "xml", "xhtml")):
                        continue
                    d_html = d_body.decode("utf-8", errors="replace")
                    results.extend(
                        self._extract_from_html_page(
                            d_html,
                            detail_url,
                            llm_client=llm_client,
                            model=model,
                        )
                    )
                if not detail_urls and not page_items and llm_client is not None and model:
                    results.extend(
                        self._extract_from_html_page(
                            html,
                            page_url,
                            llm_client=llm_client,
                            model=model,
                        )
                    )

            next_page = _find_next_page_url(next_links, anchors, page_url)
            page_url = next_page if next_page and next_page not in visited_pages else None

        return results


def build_connector(seed: SourceSeed) -> SourceConnector:
    if seed.connector_type == "json_api":
        return JsonApiConnector(seed)
    if seed.connector_type == "rss":
        return RssFeedConnector(seed)
    return HtmlPortalConnector(seed)


class DiscoveryScout:
    """Discovery / Source Scout agent enforcing non-duplicate position targets."""

    def __init__(
        self,
        connectors: Sequence[SourceConnector] | None = None,
        *,
        fetcher: HttpFetcher | None = None,
        llm_client: ChatCompletionsClient | None = None,
        model: str | None = None,
        seeds_file: str | Path | None = None,
    ):
        if connectors is not None:
            self.connectors = list(connectors)
        elif seeds_file is not None:
            self.connectors = [build_connector(seed) for seed in load_source_seeds(seeds_file)]
        else:
            self.connectors = [build_connector(seed) for seed in DEFAULT_EU_SEEDS]
        self.fetcher = fetcher or default_http_fetcher
        self.llm_client = llm_client
        self.model = model

    def run(
        self,
        *,
        is_first_run: bool,
        known_fingerprints: Iterable[str] = (),
        first_day_target: int = FIRST_DAY_TARGET_JOBS,
        daily_target: int = DAILY_NEW_TARGET_JOBS,
        completed_source_ids: Iterable[str] = (),
        initial_candidates: Sequence[dict[str, Any]] = (),
        initial_sources_checked: Sequence[dict[str, Any]] = (),
        on_source_complete: Callable[[dict[str, Any], list[dict[str, Any]], list[dict[str, Any]]], None] | None = None,
    ) -> DiscoveryResult:
        target = first_day_target if is_first_run else daily_target
        seen = set(known_fingerprints)
        completed = set(completed_source_ids)
        candidates: list[dict[str, Any]] = []
        for existing in initial_candidates:
            rec = dict(existing)
            fp = str(rec.get("discovery_fingerprint") or _raw_identity_key(rec))
            rec["discovery_fingerprint"] = fp
            seen.add(fp)
            candidates.append(rec)
        duplicates_skipped = 0
        unverified_skipped = 0
        sources_checked: list[dict[str, Any]] = [dict(s) for s in initial_sources_checked]

        for connector in self.connectors:
            if len(candidates) >= target:
                break
            if connector.seed.source_id in completed:
                continue
            fetched = connector.fetch_postings(
                fetcher=self.fetcher,
                llm_client=self.llm_client,
                model=self.model,
            )
            added_from_source = 0
            for item in fetched:
                if len(candidates) >= target:
                    break
                if not _has_verifiable_fields(item):
                    unverified_skipped += 1
                    continue
                fp = _raw_identity_key(item)
                if fp in seen:
                    duplicates_skipped += 1
                    continue
                seen.add(fp)
                record = dict(item)
                record["discovery_fingerprint"] = fp
                candidates.append(record)
                added_from_source += 1
            source_summary = {
                "source_id": connector.seed.source_id,
                "url": connector.seed.url,
                "fetched": len(fetched),
                "accepted_new": added_from_source,
            }
            sources_checked.append(source_summary)
            if on_source_complete is not None:
                on_source_complete(source_summary, list(candidates), list(sources_checked))

        new_count = len(candidates)
        shortfall = max(0, target - new_count)
        return DiscoveryResult(
            candidates=candidates,
            target_count=target,
            new_verified_count=new_count,
            duplicates_skipped=duplicates_skipped,
            unverified_skipped=unverified_skipped,
            shortfall=shortfall,
            shortfall_reported=shortfall > 0,
            sources_checked=sources_checked,
        )

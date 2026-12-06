"""Extract JobPosting entries from captured JSON-LD without network access."""

import json
from html.parser import HTMLParser


class _Scripts(HTMLParser):
    def __init__(self):
        super().__init__()
        self.active = False
        self.blocks = []

    def handle_starttag(self, tag, attrs):
        if tag == "script":
            self.active = dict(attrs).get("type", "").lower() == "application/ld+json"

    def handle_endtag(self, tag):
        if tag == "script":
            self.active = False

    def handle_data(self, data):
        if self.active:
            self.blocks.append(data)


class _Headings(HTMLParser):
    def __init__(self):
        super().__init__()
        self.active = None
        self.values = {"h1": [], "title": []}
        self.text = []

    def handle_starttag(self, tag, attrs):
        if tag in self.values:
            self.active = tag

    def handle_endtag(self, tag):
        if tag == self.active:
            self.active = None

    def handle_data(self, data):
        self.text.append(data)
        if self.active:
            self.values[self.active].append(data)


def _text_posting(html, evidence_ref):
    parser = _Headings()
    parser.feed(html)
    parser.close()
    title = " ".join(" ".join(parser.values["h1"]).split())
    body = " ".join(" ".join(parser.text).split())
    if not title or title.casefold() in {"job offer", "job details", "careers", "jobs"}:
        return None
    if len(title) > 240 or len(body) < 300:
        return None
    if not any(signal in body.casefold() for signal in (
        "apply now", "how to apply", "application deadline", "submit your application",
        "applications must", "apply for this job", "application procedure",
    )):
        return None
    return dict(
        title=title, description=body, opportunity_type="UNKNOWN",
        posting_status="UNVERIFIED", deadline_at=None, raw_deadline=None,
        canonical_apply_url=None, evidence_ref=f"{evidence_ref}#html-h1",
    )


def extract_postings(html, evidence_ref):
    parser = _Scripts()
    parser.feed(html)
    parser.close()
    result = []
    for block_index, block in enumerate(parser.blocks):
        document = json.loads(block)
        nodes = document if isinstance(document, list) else [document]
        for node in nodes:
            if not isinstance(node, dict):
                continue
            for index, item in enumerate(node.get("@graph", [node])):
                if not isinstance(item, dict) or item.get("@type") != "JobPosting" or not item.get("title"):
                    continue
                result.append(dict(
                    title=item["title"], description=item.get("description"),
                    opportunity_type="UNKNOWN", posting_status="UNVERIFIED",
                    deadline_at=None, raw_deadline=item.get("validThrough"),
                    canonical_apply_url=None,
                    evidence_ref=f"{evidence_ref}#jsonld-{block_index}-{len(result)}-{index}",
                ))
    if not result:
        fallback = _text_posting(html, evidence_ref)
        if fallback:
            result.append(fallback)
    return result

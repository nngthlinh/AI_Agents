"""Validate reviewed discovery records without an external model call."""
from datetime import date
import hashlib
import json
from pathlib import Path

from .private_data import private_path

def digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def pointer_value(document, pointer):
    value = document
    for part in pointer.lstrip('/').split('/'):
        part = part.replace('~1', '/').replace('~0', '~')
        value = value[int(part)] if isinstance(value, list) else value[part]
    return value


def availability(record, today):
    """Explicit closed/conflicting evidence wins over future deadlines and HTTP 200."""
    state = record.get('availability', 'UNKNOWN')
    if state in {'CLOSED', 'CONFLICT', 'UNKNOWN'}:
        return state
    deadline = record.get('deadline')
    if deadline and date.fromisoformat(deadline) < today:
        return 'CLOSED'
    if date.fromisoformat(record['checked_date']) < today:
        return 'STALE'
    return state


def load_reviewed(path, root, today=None):
    root, path = Path(root), Path(path)
    data = json.loads(path.read_text(encoding='utf-8'))
    today = today or date.today()
    profile = json.loads((root / 'cv_profile_v9.json').read_text(encoding='utf-8'))
    if digest(root / 'cv_profile_v9.json') != data['cv_sha256']:
        raise ValueError('CV changed: review evidence before rebuilding shortlist')
    seen = set()
    ranks = set()
    for job in data['candidates']:
        uid = job['job_uid']
        if uid in seen:
            raise ValueError('Duplicate candidate ID: ' + uid)
        seen.add(uid)
        if job['reviewer'] != 'assistant':
            raise ValueError('Discovery review cannot impersonate user feedback')
        if job['eligibility_status'] not in {'UNVERIFIED', 'CONFIRMED_INELIGIBLE', 'VERIFIED'}:
            raise ValueError('Invalid eligibility state')
        if job['eligibility_status'] != 'UNVERIFIED' and not job.get('eligibility_evidence'):
            raise ValueError('Eligibility requires explicit supporting evidence')
        for evidence in job.get('cv_evidence', []):
            if pointer_value(profile, evidence['pointer']) != evidence['quote']:
                raise ValueError('CV evidence mismatch: ' + uid)
        source = private_path(root, job['source_snapshot'])
        if digest(source) != job['source_sha256']:
            raise ValueError('JD snapshot changed: ' + uid)
        snapshot = json.loads(source.read_text(encoding='utf-8'))
        if snapshot['url'] != job['source_url'] or snapshot['checked_at'][:10] != job['checked_date']:
            raise ValueError('Source URL/date mismatch: ' + uid)
        raw = source.with_suffix('.html')
        if snapshot.get('sha256') and (not raw.exists() or digest(raw) != snapshot['sha256']):
            raise ValueError('Captured HTTP body changed: ' + uid)
        if job.get('application_snapshot') and digest(private_path(root, job['application_snapshot'])) != job['application_sha256']:
            raise ValueError('Application snapshot changed: ' + uid)
        quote = job.get('jd_quote', '')
        if quote and quote not in snapshot['text']:
            raise ValueError('JD quote not in snapshot: ' + uid)
        if len(quote.split()) > 25:
            raise ValueError('Use a short JD excerpt')
        rank = job.get('priority')
        if rank is not None:
            if rank in ranks or rank < 1 or not job.get('cv_evidence') or not quote:
                raise ValueError('Invalid shortlist evidence or order: ' + uid)
            ranks.add(rank)
            if job['availability'] not in {'ADVERTISED_OPEN', 'OPEN_UNTIL_FILLED'}:
                raise ValueError('Unverified vacancy cannot enter shortlist: ' + uid)
            if job['eligibility_status'] == 'CONFIRMED_INELIGIBLE':
                raise ValueError('Ineligible candidate cannot enter shortlist: ' + uid)
        job['current_availability'] = availability(job, today)
    return data


def shortlist(jobs):
    """No quota filling, track balancing, old scores, or inferred visa permission."""
    return sorted((j for j in jobs if j.get('priority') is not None
                   and j['current_availability'] in {'ADVERTISED_OPEN', 'OPEN_UNTIL_FILLED', 'STALE'}
                   and j.get('decision') != 'Bỏ qua'), key=lambda j: j['priority'])

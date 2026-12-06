"""User-owned feedback on All_Jobs, imported by stable Job ID; blank edits are deliberate clears."""
from copy import deepcopy
from datetime import datetime, timezone

ALL_JOBS_SHEET = 'All_Jobs'
FIELDS = ('decision', 'comments', 'application_status')
DECISIONS = ('', 'Quan tâm', 'Để sau', 'Bỏ qua')
STATUSES = ('', 'Chưa ứng tuyển', 'Đang chuẩn bị', 'Đã ứng tuyển', 'Phỏng vấn', 'Đề nghị', 'Đã đóng')

HEADER_MAPPING = {
    'decision': 'Quyết định của bạn',
    'comments': 'Ghi chú của bạn',
    'application_status': 'Trạng thái ứng tuyển của bạn',
}


def read_feedback(workbook):
    """Read user feedback columns strictly from the All_Jobs sheet."""
    if ALL_JOBS_SHEET not in workbook.sheetnames:
        raise ValueError(f'Missing {ALL_JOBS_SHEET} sheet; refusing to discard feedback')
    ws = workbook[ALL_JOBS_SHEET]
    headers = {c.value: c.column for c in ws[1] if c.value}
    required = ['Job ID', 'Quyết định của bạn', 'Ghi chú của bạn']
    if any(h not in headers for h in required):
        raise ValueError('Missing feedback columns in All_Jobs')
    result = {}
    for row in ws.iter_rows(min_row=2):
        uid = row[headers['Job ID'] - 1].value
        if uid is None or str(uid).strip() == '':
            if any(c.value is not None and str(c.value).strip() != '' for c in row):
                raise ValueError('Row has no Job ID; cannot safely merge')
            continue
        uid = str(uid).strip()
        if uid in result:
            raise ValueError('Duplicate Job ID in workbook: ' + uid)
        values = {}
        for key, header in HEADER_MAPPING.items():
            if header not in headers:
                values[key] = ''
                continue
            cell = row[headers[header] - 1]
            if cell.data_type == 'f':
                raise ValueError('Feedback formula is not a decision: ' + uid)
            values[key] = '' if cell.value is None else str(cell.value)
        result[uid] = values
    return result


def merge_feedback(ledger, incoming, revision=None, source='Job_Review.xlsx'):
    """Merge incoming user feedback by Job ID while keeping an audit history."""
    result = deepcopy(ledger or {'version': 1, 'records': {}, 'history': []})
    now = datetime.now(timezone.utc).isoformat()
    for uid, values in incoming.items():
        previous = result['records'].get(uid, {k: '' for k in FIELDS})
        current = {k: values.get(k, previous.get(k, '')) for k in FIELDS}
        if current != {k: previous.get(k, '') for k in FIELDS}:
            result['history'].append({
                'job_uid': uid,
                'before': {k: previous.get(k, '') for k in FIELDS},
                'after': dict(current),
                'at': now,
                'actor': 'user',
                'source': source,
                'workbook_sha256': revision,
            })
            current['updated_at'] = now
        elif 'updated_at' in previous:
            current['updated_at'] = previous['updated_at']
        result['records'][uid] = current
    return result

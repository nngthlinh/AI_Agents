"""Read synced Job_Review.xlsx (All_Jobs, Shortlist, Low_Match) and application folders."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
from threading import RLock
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from openpyxl import load_workbook

from src.config import DEFAULT_WORKBOOK_FILENAME, SHEET_ALL_JOBS, SHEET_LOW_MATCH, SHEET_SHORTLIST
from .export import (
    feedback_revision,
    is_low_match_score,
    is_shortlisted_flag,
    parse_match_score,
    read_all_jobs_rows,
    update_user_feedback,
)
from .feedback import DECISIONS, STATUSES, read_feedback
from .private_data import private_path


def brussels_today():
    try:
        return datetime.now(ZoneInfo('Europe/Brussels')).date()
    except ZoneInfoNotFoundError:
        now = datetime.now(timezone.utc)

        def last_sunday(month):
            end = datetime(now.year, month + 1, 1, tzinfo=timezone.utc) - timedelta(days=1)
            return (end - timedelta(days=(end.weekday() + 1) % 7)).replace(hour=1)

        offset = 2 if last_sunday(3) <= now < last_sunday(10) else 1
        return (now + timedelta(hours=offset)).date()


def _availability_code(posting_status: str) -> str:
    text = (posting_status or '').strip().casefold()
    if any(token in text for token in ('đã đóng', 'da dong', 'closed', 'expired', 'hết hạn')):
        return 'CLOSED'
    if any(token in text for token in ('đang', 'open', 'mở')):
        return 'ADVERTISED_OPEN'
    if 'stale' in text or 'kiểm tra' in text:
        return 'STALE'
    return 'UNKNOWN'


def _iso_date_prefix(value: str) -> str:
    raw = (value or '').strip()
    if len(raw) >= 10 and raw[4] == '-' and raw[7] == '-':
        return raw[:10]
    return ''


class DashboardStore:
    """Read-only snapshot mirror reader (with local Excel user-feedback saving)."""

    def __init__(self, root, data_dir=None, workbook_name=DEFAULT_WORKBOOK_FILENAME):
        self.root = Path(root)
        self.folder = Path(data_dir) if data_dir else self.root
        self.workbook_name = workbook_name
        self.lock = RLock()

    def _workbook_path(self) -> Path:
        return self.folder / self.workbook_name

    def _resolve_package_dir(self, uid: str, raw_dir: str = '') -> Path | None:
        candidates = []
        if raw_dir and not Path(raw_dir).is_absolute():
            candidates.append(raw_dir)
        candidates.extend([f'applications/{uid}', f'shortlist/{uid}', uid])
        for rel in candidates:
            try:
                resolved = private_path(self.folder, rel)
            except ValueError:
                continue
            if resolved.is_dir():
                return resolved
        return None

    def _load_report(self) -> dict:
        for name in ('run_report.json', 'mvp11_run_report.json'):
            path = self.folder / name
            if path.is_file():
                try:
                    return json.loads(path.read_text(encoding='utf-8'))
                except ValueError:
                    return {}
        return {}

    def state(self):
        with self.lock:
            if (self.folder / '.review-refresh.lock').exists():
                raise FileExistsError('Review update in progress')
            wb_path = self._workbook_path()
            if not wb_path.is_file():
                raise FileNotFoundError(f'Missing workbook: {wb_path}')
            revision = feedback_revision(self.folder)
            wb = load_workbook(wb_path, read_only=True)
            try:
                missing_sheets = [
                    name for name in (SHEET_ALL_JOBS, SHEET_SHORTLIST, SHEET_LOW_MATCH)
                    if name not in wb.sheetnames
                ]
                if missing_sheets:
                    raise ValueError(f'Workbook missing required sheets: {", ".join(missing_sheets)}')
                feedback = read_feedback(wb)
                rows = read_all_jobs_rows(wb)
            finally:
                wb.close()

            jobs = []
            shortlist_count = 0
            low_match_count = 0
            for idx, row in enumerate(rows, start=1):
                uid = row['Job ID'].strip()
                fb = feedback.get(uid, {'decision': '', 'comments': '', 'application_status': ''})
                score = parse_match_score(row.get('Điểm phù hợp (%)'))
                shortlisted = is_shortlisted_flag(row.get('Shortlist'))
                low_match = is_low_match_score(score)
                if shortlisted:
                    shortlist_count += 1
                if low_match:
                    low_match_count += 1

                tracks = [
                    part.strip() for part in row.get('Hướng nghề', '').split(';') if part.strip()
                ]
                posting_status = row.get('Trạng thái tuyển', '')
                checked_date = row.get('Kiểm tra ngày', '')
                match_reason = row.get('Lý do chọn / loại', '')
                missing_info = row.get('Thông tin thiếu', '')
                uncertainty = row.get('Mức độ chưa chắc chắn', '')
                published_criteria = row.get('Tiêu chí công bố', '')
                expert_assessment = row.get('Nhận định expert', '')
                application_method = row.get('Phương thức nộp', '')
                application_url = row.get('Link ứng tuyển', '')
                package_status = row.get('Trạng thái hồ sơ', '')
                review_rounds = row.get('Số vòng Writer-Reviewer', '')
                reviewer_verdict = row.get('Kết luận Reviewer', '')
                package_dir = row.get('Thư mục hồ sơ', '')

                jobs.append({
                    'job_uid': uid,
                    'employer': row.get('Công ty', ''),
                    'title': row.get('Vị trí', ''),
                    'role_type': row.get('Loại cơ hội', ''),
                    'tracks': tracks,
                    'country': row.get('Địa điểm', ''),
                    'professor_or_group': row.get('Giáo sư / Nhóm', ''),
                    'posting_status': posting_status,
                    'current_availability': _availability_code(posting_status),
                    'fit_score': score,
                    'shortlisted': shortlisted,
                    'in_shortlist': shortlisted,
                    'in_low_match': low_match,
                    'priority': idx if shortlisted else None,
                    'match_reason': match_reason,
                    'fit_reason': match_reason,
                    'uncertainty': uncertainty,
                    'missing_info': missing_info,
                    'required_gaps': missing_info,
                    'preferred_gaps': '',
                    'published_criteria': published_criteria,
                    'expert_assessment': expert_assessment,
                    'deadline': _iso_date_prefix(row.get('Hạn ứng tuyển', '')) or None,
                    'deadline_raw': row.get('Hạn ứng tuyển', ''),
                    'source_url': row.get('Link nguồn', ''),
                    'application_method': application_method,
                    'application_url': application_url or row.get('Link nguồn', ''),
                    'application_check': (
                        f'{application_method} · {application_url}'.strip(' ·')
                        if (application_method or application_url)
                        else 'Xem link nguồn.'
                    ),
                    'checked_date': checked_date,
                    'package_status': package_status,
                    'review_rounds': review_rounds,
                    'reviewer_verdict': reviewer_verdict,
                    'package_dir': package_dir,
                    'language': 'Theo yêu cầu JD (mặc định English)',
                    'permit': '',
                    'source_note': (
                        f'Điểm: {row.get("Điểm phù hợp (%)", "—")}% · '
                        f'Chưa chắc chắn: {uncertainty or "—"} · '
                        f'Hồ sơ: {package_status or "Chưa tạo"}'
                    ),
                    'cv_evidence': [],
                    'jd_quote': published_criteria,
                    'historical': False,
                    **fb,
                })

            jobs.sort(key=lambda j: (
                not j['in_shortlist'],
                -(j['fit_score'] if j['fit_score'] is not None else -1),
                str(j['employer']),
            ))

            ledger_path = self.folder / 'feedback.json'
            ledger = json.loads(ledger_path.read_text(encoding='utf-8')) if ledger_path.exists() else {}
            report = self._load_report()

            if feedback_revision(self.folder) != revision:
                raise ValueError('Feedback conflict: workbook changed; reload')

            today_iso = brussels_today().isoformat()
            return {
                'jobs': jobs,
                'revision': revision,
                'today': today_iso,
                'source_review_date': report.get('as_of', today_iso),
                'decisions': list(DECISIONS),
                'application_statuses': list(STATUSES),
                'history': list(reversed(ledger.get('history', []))),
                'run': {
                    **report,
                    'reviewed_candidates': len(jobs),
                    'api_completion_calls': report.get('api_completion_calls', 0),
                    'gateway_quota_this_run': report.get('gateway_quota_this_run', 0),
                },
                'online_sheets_sync': False,
                'stats': {
                    'shortlist': shortlist_count,
                    'low_match': low_match_count,
                    'total': len(jobs),
                    'interested': sum(j['decision'] == 'Quan tâm' for j in jobs),
                    'tracking': sum(
                        j['application_status'] not in ('', 'Chưa ứng tuyển') for j in jobs
                    ),
                    'countries': len({j['country'] for j in jobs if j['in_shortlist'] and j['country']}),
                },
            }

    def save(self, uid, fields, revision):
        with self.lock:
            update_user_feedback(
                self.folder,
                uid,
                fields,
                revision,
                today=brussels_today(),
                workbook_name=self.workbook_name,
            )
            return self.state()

    def snapshot_applications(self) -> dict:
        """Return a read-only summary of synced shortlist application folders."""
        current = self.state()
        shortlisted_jobs = [j for j in current['jobs'] if j['in_shortlist']]
        recommendations = []
        packages = {}
        for job in shortlisted_jobs:
            uid = job['job_uid']
            pkg_dir = self._resolve_package_dir(uid, job.get('package_dir', ''))
            pkg_info = self._read_package_dir(uid, pkg_dir, job)
            if pkg_info:
                packages[uid] = pkg_info
            recommendations.append({
                'job_uid': uid,
                'label': f"{job['employer']} — {job['title']}".strip(' —'),
                'deadline': job['deadline'] or '9999-12-31',
                'focus': job['role_type'] or 'PhD / Industry',
                'recommendation': f"Shortlist · Điểm {job['fit_score'] if job['fit_score'] is not None else '—'}%",
                'reason': job['match_reason'],
                'tradeoff': job['uncertainty'],
                'eligibility': job['missing_info'],
                'english_note': job['language'],
                'permit_note': job['application_check'],
                'source_url': job['source_url'],
                'checklist': [
                    f"Phương thức nộp: {job['application_method'] or 'Xem JD'}",
                    f"Link nộp: {job['application_url'] or job['source_url'] or 'Chưa có'}",
                    f"Kết luận Reviewer: {job['reviewer_verdict'] or 'Chưa có'}",
                ],
            })
        return {
            'runs': [],
            'active': False,
            'recommendations': recommendations,
            'packages': packages,
            'facts': {
                'revision': current['revision'],
                'facts': {
                    'english': 'Profile do Colab runtime quản lý và xác nhận trước khi chạy.',
                    'experience_months': '',
                    'academic_rank': '',
                    'documents': '',
                },
            },
            'explanation': 'Chế độ đọc kết quả đã đồng bộ từ Google Drive. Mọi tác vụ agent/Writer/Reviewer chạy trên Colab.',
            'controls': {
                'stopped': True,
                'modules': {'prepare': False, 'verify': False, 'compare': False, 'plan': False},
            },
        }

    def _read_package_dir(self, uid: str, pkg_dir: Path | None, job: dict) -> dict | None:
        if pkg_dir is None:
            return None
        docs = {'cv': '', 'letter': '', 'answers': '', 'review_log': ''}
        file_map = {
            'cv': ('cv.md', 'cv.txt', 'CV.md'),
            'letter': ('cover_letter.md', 'letter.md', 'cover_letter.txt'),
            'answers': ('answers.md', 'answers.txt'),
            'review_log': ('writer_reviewer_log.md', 'writer_reviewer_log.json', 'review_log.json'),
        }
        for key, names in file_map.items():
            for name in names:
                candidate = pkg_dir / name
                if candidate.is_file():
                    docs[key] = candidate.read_text(encoding='utf-8', errors='replace')
                    break

        submission_info = {
            'application_method': job.get('application_method', ''),
            'application_url': job.get('application_url', ''),
            'source_url': job.get('source_url', ''),
            'deadline': job.get('deadline', ''),
        }
        sub_file = pkg_dir / 'submission_info.json'
        if sub_file.is_file():
            try:
                submission_info.update(json.loads(sub_file.read_text(encoding='utf-8')))
            except ValueError:
                pass

        verdict_detail = {}
        verdict_file = pkg_dir / 'reviewer_verdict.json'
        if verdict_file.is_file():
            try:
                verdict_detail = json.loads(verdict_file.read_text(encoding='utf-8'))
            except ValueError:
                verdict_detail = {}

        paused_questions = []
        paused_file = pkg_dir / 'paused_questions.json'
        if paused_file.is_file():
            try:
                paused_questions = list(json.loads(paused_file.read_text(encoding='utf-8')).get('questions') or [])
            except ValueError:
                paused_questions = []

        files = sorted(p.name for p in pkg_dir.iterdir() if p.is_file())
        verdict_summary = verdict_detail.get('reviewer_verdict') or job.get('reviewer_verdict') or 'Xem log trong thư mục hồ sơ.'
        verdict_status = verdict_detail.get('status') or job.get('package_status') or 'Synced'
        remaining = list(verdict_detail.get('remaining_issues') or [])

        return {
            'job_uid': uid,
            'version': 'synced',
            'status': verdict_status,
            'rounds_completed': verdict_detail.get('rounds_completed', job.get('review_rounds', '')),
            'created_at': job.get('checked_date') or brussels_today().isoformat(),
            'intact': True,
            'facts_changed': False,
            'documents': docs,
            'files': files,
            'review_log': docs['review_log'],
            'submission_info': submission_info,
            'paused_questions': paused_questions,
            'versions': [{'version': 'synced', 'created_at': job.get('checked_date') or brussels_today().isoformat(), 'author': 'colab'}],
            'workflow_state': verdict_status,
            'workflow_history': [],
            'technical_review': None,
            'model_review': {
                'model': 'Expert Reviewer (Colab)',
                'actual_quota': '-',
                'result': {
                    'summary': verdict_summary,
                    'verdict': verdict_status,
                    'issues': [
                        {'document': 'Hạn chế / Vấn đề còn lại', 'reason': item, 'quote': ''}
                        for item in remaining
                    ],
                },
            } if (verdict_summary or remaining) else None,
        }

    def get_application_package(self, uid: str) -> dict:
        snapshot = self.snapshot_applications()
        if uid not in snapshot['packages']:
            raise ValueError('Application package not found for ' + uid)
        return snapshot['packages'][uid]

    def read_application_artifact(self, uid: str, filename: str) -> bytes:
        current = self.state()
        job = next((j for j in current['jobs'] if j['job_uid'] == uid), None)
        if job is None:
            raise ValueError('Unknown Job ID: ' + uid)
        pkg_dir = self._resolve_package_dir(uid, job.get('package_dir', ''))
        if pkg_dir is None:
            raise FileNotFoundError('Application folder not found')
        target = private_path(pkg_dir, filename)
        if not target.is_file():
            raise FileNotFoundError('Artifact not found: ' + filename)
        return target.read_bytes()

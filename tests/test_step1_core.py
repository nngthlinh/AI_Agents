"""Offline synthetic unit tests for Step 1 (config, 3-sheet Excel, snapshot mirror dashboard)."""
from __future__ import annotations

from datetime import date
import http.client
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import unittest

from openpyxl import Workbook, load_workbook

from src.config import (
    AGENT_ROLES,
    CHAT_COMPLETIONS_ENDPOINT,
    DEFAULT_MODEL,
    FIRST_DAY_TARGET_JOBS,
    FOLLOW_REDIRECTS,
    MAX_WRITER_REVIEWER_ROUNDS,
    SECRET_NAME,
    SHEET_ALL_JOBS,
    SHEET_LOW_MATCH,
    SHEET_SHORTLIST,
    build_chat_headers,
    load_config,
)
from src.core.dashboard_server import DashboardServer
from src.core.dashboard_store import DashboardStore
from src.core.export import is_low_match_score, write_or_refresh_workbook
from src.core.feedback import read_feedback


def _synthetic_jobs():
    return [
        {
            'job_uid': 'job_phd_01',
            'employer': 'TU Delft',
            'title': 'PhD in Scientific ML',
            'role_type': 'PhD',
            'tracks': ['AI_RESEARCH'],
            'country': 'Netherlands',
            'professor_or_group': 'Prof. Van Dijk Lab',
            'posting_status': 'Đang tuyển',
            'fit_score': 88,
            'shortlisted': True,
            'match_reason': 'Khớp chuyên ngành PDE + ML.',
            'uncertainty': 'Thấp',
            'missing_info': '',
            'published_criteria': 'MSc in CS/Math.',
            'expert_assessment': 'Strong academic fit.',
            'deadline': '2026-12-31',
            'source_url': 'https://example.edu/phd-01',
            'application_method': 'Online portal',
            'application_url': 'https://apply.example.edu/phd-01',
            'checked_date': '2026-12-05',
            'package_status': 'Đạt',
            'review_rounds': 3,
            'reviewer_verdict': 'Đạt yêu cầu, không bịa đặt.',
            'package_dir': 'applications/job_phd_01',
        },
        {
            'job_uid': 'job_ind_mid',
            'employer': 'EuroTech',
            'title': 'Backend Engineer',
            'role_type': 'Industry',
            'tracks': ['ENGINEERING'],
            'country': 'Germany',
            'posting_status': 'đã đóng',
            'fit_score': 42,
            'shortlisted': False,
            'match_reason': 'Ngoài trọng tâm nhưng trên ngưỡng 15%.',
            'uncertainty': 'Trung bình',
            'source_url': 'https://example.com/ind-mid',
            'checked_date': '2026-12-05',
        },
        {
            'job_uid': 'job_low_01',
            'employer': '=SUM(1,2)',
            'title': 'Sales Intern',
            'role_type': 'Industry',
            'tracks': ['BUSINESS'],
            'country': 'France',
            'posting_status': 'Đang tuyển',
            'fit_score': 12,
            'shortlisted': False,
            'match_reason': 'Không khớp chuyên môn cốt lõi.',
            'uncertainty': 'Thấp',
            'source_url': 'https://example.com/low-01',
            'checked_date': '2026-12-05',
        },
    ]


class ConfigTests(unittest.TestCase):
    def test_defaults_and_non_secret_storage(self):
        cfg = load_config(env={'TEAMSOCLO_API_KEY': 'fake-secret-must-not-be-copied'})
        self.assertEqual(cfg.api.chat_completions_url, CHAT_COMPLETIONS_ENDPOINT)
        self.assertEqual(cfg.api.protocol, 'openai_chat_completions')
        self.assertIs(cfg.api.follow_redirects, FOLLOW_REDIRECTS)
        self.assertFalse(cfg.api.follow_redirects)
        self.assertEqual(cfg.api.secret_name, SECRET_NAME)
        self.assertEqual(cfg.limits.first_day_target_jobs, FIRST_DAY_TARGET_JOBS)
        self.assertEqual(cfg.limits.max_writer_reviewer_rounds, MAX_WRITER_REVIEWER_ROUNDS)
        for role in AGENT_ROLES:
            self.assertEqual(cfg.models.for_role(role), DEFAULT_MODEL)
        self.assertNotIn('fake-secret-must-not-be-copied', repr(cfg))

    def test_configurable_model_and_prefix(self):
        cfg = load_config(
            env={
                'AI_JOB_HUNTER_MODEL_PREFIX': 'openai',
                'AI_JOB_HUNTER_MODEL_REVIEWER': 'claude-haiku-4-5',
            }
        )
        self.assertEqual(cfg.models.for_role('discovery'), 'openai/claude-opus-5')
        self.assertEqual(cfg.models.for_role('reviewer'), 'openai/claude-haiku-4-5')

    def test_build_chat_headers(self):
        headers = build_chat_headers('synthetic-token')
        self.assertEqual(headers['Authorization'], 'Bearer synthetic-token')
        self.assertEqual(headers['Content-Type'], 'application/json')
        self.assertEqual(headers['Accept'], 'application/json')
        self.assertTrue(headers.get('User-Agent'))
        self.assertNotIn('Python-urllib', headers['User-Agent'])
        with self.assertRaises(ValueError):
            build_chat_headers('')


class ExcelThreeSheetTests(unittest.TestCase):
    def test_three_sheets_derived_from_all_jobs_and_feedback_preserved(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)
            report = write_or_refresh_workbook(out, _synthetic_jobs(), today=date(2026, 12, 5))
            self.assertEqual(report['total_jobs'], 3)
            self.assertEqual(report['shortlist_count'], 1)
            self.assertEqual(report['low_match_count'], 1)
            self.assertEqual(report['closed_count'], 1)

            wb = load_workbook(out / 'Job_Review.xlsx')
            try:
                self.assertEqual(wb.sheetnames[:3], [SHEET_ALL_JOBS, SHEET_SHORTLIST, SHEET_LOW_MATCH])
                all_ids = [r[0] for r in wb[SHEET_ALL_JOBS].iter_rows(min_row=2, values_only=True)]
                short_ids = [r[0] for r in wb[SHEET_SHORTLIST].iter_rows(min_row=2, values_only=True)]
                low_ids = [r[0] for r in wb[SHEET_LOW_MATCH].iter_rows(min_row=2, values_only=True)]
                self.assertEqual(all_ids, ['job_phd_01', 'job_ind_mid', 'job_low_01'])
                self.assertEqual(short_ids, ['job_phd_01'])
                # Rejected job with score 42% stays in All_Jobs only; 12% goes to Low_Match.
                self.assertEqual(low_ids, ['job_low_01'])
                # Formula injection cell is stored as literal string.
                employer_cell = wb[SHEET_ALL_JOBS].cell(4, 2)
                self.assertEqual(employer_cell.value, '=SUM(1,2)')
                self.assertEqual(employer_cell.data_type, 's')
            finally:
                wb.close()

            store = DashboardStore(out, out)
            state = store.state()
            updated = store.save(
                'job_phd_01',
                {'decision': 'Quan tâm', 'comments': 'Ưu tiên nộp sớm'},
                state['revision'],
            )
            phd = next(j for j in updated['jobs'] if j['job_uid'] == 'job_phd_01')
            self.assertEqual(phd['decision'], 'Quan tâm')
            self.assertEqual(phd['comments'], 'Ưu tiên nộp sớm')

            # Refreshing jobs preserves user feedback by Job ID.
            write_or_refresh_workbook(out, _synthetic_jobs(), today=date(2026, 12, 5))
            wb2 = load_workbook(out / 'Job_Review.xlsx')
            try:
                fb = read_feedback(wb2)
                self.assertEqual(fb['job_phd_01']['decision'], 'Quan tâm')
                self.assertEqual(fb['job_phd_01']['comments'], 'Ưu tiên nộp sớm')
            finally:
                wb2.close()

    def test_low_match_boundaries(self):
        self.assertTrue(is_low_match_score(0))
        self.assertTrue(is_low_match_score(15))
        self.assertTrue(is_low_match_score('12%'))
        self.assertFalse(is_low_match_score(15.1))
        self.assertFalse(is_low_match_score(None))

    def test_read_feedback_rejects_missing_all_jobs(self):
        wb = Workbook()
        wb.active.title = 'Tất cả cơ hội'
        with self.assertRaises(ValueError):
            read_feedback(wb)
        wb.close()


class DashboardMirrorTests(unittest.TestCase):
    def test_snapshot_mirror_serves_state_and_blocks_agent_posts(self):
        root = Path(__file__).resolve().parents[1]
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)
            write_or_refresh_workbook(out, _synthetic_jobs(), today=date(2026, 12, 5))
            pkg_dir = out / 'applications' / 'job_phd_01'
            pkg_dir.mkdir(parents=True)
            (pkg_dir / 'cv.md').write_text('# Synthetic CV', encoding='utf-8')
            (pkg_dir / 'writer_reviewer_log.md').write_text('Round 1: Approved', encoding='utf-8')

            server = DashboardServer(root, port=0, data_dir=out, mode='colab-dashboard')
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            port = server.server_address[1]
            try:
                conn = http.client.HTTPConnection('127.0.0.1', port, timeout=5)
                conn.request('GET', '/api/state', headers={'Host': f'127.0.0.1:{port}'})
                res = conn.getresponse()
                self.assertEqual(res.status, 200)
                payload = json.loads(res.read().decode('utf-8'))
                self.assertEqual(payload['stats']['total'], 3)
                self.assertEqual(payload['stats']['shortlist'], 1)
                self.assertEqual(payload['stats']['low_match'], 1)
                self.assertFalse(payload['runtime']['model_api_available_here'])
                token = payload['token']

                conn.request('GET', '/api/agent', headers={'Host': f'127.0.0.1:{port}'})
                res = conn.getresponse()
                self.assertEqual(res.status, 200)
                agent_payload = json.loads(res.read().decode('utf-8'))
                self.assertIn('job_phd_01', agent_payload['packages'])
                self.assertEqual(agent_payload['packages']['job_phd_01']['documents']['cv'], '# Synthetic CV')

                conn.request('GET', '/api/applications/job_phd_01/synced/cv.md', headers={'Host': f'127.0.0.1:{port}'})
                res = conn.getresponse()
                self.assertEqual(res.status, 200)
                self.assertEqual(res.read().decode('utf-8'), '# Synthetic CV')

                # Path traversal must be rejected.
                conn.request('GET', '/api/applications/job_phd_01/..%2F..%2Ffeedback.json', headers={'Host': f'127.0.0.1:{port}'})
                res = conn.getresponse()
                res.read()
                self.assertEqual(res.status, 422)

                # Agent / model mutations must be blocked in snapshot mirror mode.
                conn.request(
                    'POST',
                    '/api/agent/tasks',
                    body=json.dumps({'goal': 'test', 'request_id': '1'}),
                    headers={
                        'Host': f'127.0.0.1:{port}',
                        'Content-Type': 'application/json',
                        'X-JobHunter-Token': token,
                    },
                )
                res = conn.getresponse()
                res.read()
                self.assertEqual(res.status, 409)

                # User feedback PATCH still works locally on Job_Review.xlsx.
                conn.request(
                    'PATCH',
                    '/api/jobs/job_phd_01/feedback',
                    body=json.dumps({'fields': {'decision': 'Quan tâm'}, 'revision': payload['revision']}),
                    headers={
                        'Host': f'127.0.0.1:{port}',
                        'Content-Type': 'application/json',
                        'X-JobHunter-Token': token,
                    },
                )
                res = conn.getresponse()
                self.assertEqual(res.status, 200)
                patched = json.loads(res.read().decode('utf-8'))
                self.assertEqual(patched['stats']['interested'], 1)
                conn.close()
            finally:
                server.shutdown()
                server.server_close()

    def test_run_dashboard_cli_help(self):
        root = Path(__file__).resolve().parents[1]
        proc = subprocess.run(
            [sys.executable, str(root / 'scripts' / 'run_dashboard.py'), '--help'],
            cwd=str(root),
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn('--data-dir', proc.stdout)


if __name__ == '__main__':
    unittest.main()

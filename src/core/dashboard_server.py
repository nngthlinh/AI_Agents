"""Read-only localhost snapshot mirror dashboard (no AgentCore, no live API calls)."""
from __future__ import annotations

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import secrets
from urllib.parse import unquote, urlsplit

from src.config import DEFAULT_WORKBOOK_FILENAME
from .dashboard_store import DashboardStore
from .private_data import private_root

ASSETS = {
    '/': 'index.html',
    '/styles.css': 'styles.css',
    '/app.js': 'app.js',
    '/ui.js': 'ui.js',
    '/state.js': 'state.js',
    '/icons.js': 'icons.js',
    '/favicon.svg': 'favicon.svg',
    '/agent.js': 'agent.js',
    '/agent.css': 'agent.css',
    '/knowledge.js': 'knowledge.js',
}
MIMES = {
    '.html': 'text/html; charset=utf-8',
    '.css': 'text/css; charset=utf-8',
    '.js': 'text/javascript; charset=utf-8',
    '.svg': 'image/svg+xml',
}
MIRROR_BLOCKED_MSG = (
    'Dashboard localhost chỉ là snapshot mirror (read-only). '
    'Không có quyền chạy agent, gọi model/API hoặc retry; hãy thực hiện trên Google Colab.'
)


def _resolve_snapshot_folder(data_dir: Path, workbook_name: str = DEFAULT_WORKBOOK_FILENAME) -> Path:
    """Resolve synced Drive folder whether workbook sits at root or under project_review/."""
    manifest = data_dir / 'dashboard_snapshot_manifest.json'
    if manifest.is_file():
        snapshot = json.loads(manifest.read_text(encoding='utf-8'))
        if snapshot.get('runtime') != 'colab' or snapshot.get('source') != 'colab_drive_export':
            raise ValueError('Snapshot manifest is not a Colab dashboard export.')
    if (data_dir / workbook_name).is_file():
        return data_dir
    nested = data_dir / 'project_review'
    if (nested / workbook_name).is_file():
        return nested
    return data_dir


class DashboardServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(
        self,
        root,
        port=8765,
        data_dir=None,
        mode='colab-dashboard',
        *,
        private_data_dir=None,
    ):
        workspace_root = Path(root)
        self.mode = mode
        self.assets = workspace_root / 'dashboard'
        if data_dir is not None:
            resolved_root = Path(data_dir).expanduser().resolve()
            self.runtime_root = resolved_root
            folder = _resolve_snapshot_folder(resolved_root)
            self.store = DashboardStore(resolved_root, folder)
        elif mode == 'colab-dashboard':
            raise ValueError('colab-dashboard requires --data-dir <synced-data-dir>.')
        else:
            self.runtime_root = private_root(workspace_root, explicit=private_data_dir)
            self.store = DashboardStore(self.runtime_root, self.runtime_root)

        self.token = secrets.token_urlsafe(32)
        super().__init__(('127.0.0.1', port), DashboardHandler)

    @property
    def colab_backed(self):
        return self.mode == 'colab-dashboard'

    def runtime_info(self):
        return {
            'mode': self.mode,
            'label': 'Localhost dashboard · Snapshot mirror',
            'execution_authority': 'Colab',
            'model_api_available_here': False,
            'message': 'Localhost chỉ đọc dữ liệu đồng bộ từ Drive và lưu ghi chú Excel. Agent/model/API chạy trên Colab.',
        }


class DashboardHandler(BaseHTTPRequestHandler):
    server_version = 'JobHunterMirror/2.0'

    def log_message(self, fmt, *args):
        pass

    def _allowed(self, mutating=False):
        port = self.server.server_address[1]
        hosts = {f'127.0.0.1:{port}', f'localhost:{port}'}
        if self.headers.get('Host') not in hosts:
            return False
        origin = self.headers.get('Origin')
        if origin and origin not in {f'http://{h}' for h in hosts}:
            return False
        if self.headers.get('Sec-Fetch-Site') == 'cross-site':
            return False
        if mutating:
            return (
                self.headers.get('Content-Type', '').split(';')[0] == 'application/json'
                and secrets.compare_digest(
                    self.headers.get('X-JobHunter-Token', ''),
                    self.server.token,
                )
            )
        return True

    def _send(self, code, body, content_type='application/json; charset=utf-8', headers=None):
        if not isinstance(body, bytes):
            body = json.dumps(body, ensure_ascii=False).encode('utf-8')
        self.send_response(code)
        self.send_header('Content-Type', content_type)
        self.send_header('Content-Length', str(len(body)))
        self.send_header('Cache-Control', 'no-store')
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.send_header('Referrer-Policy', 'no-referrer')
        self.send_header(
            'Content-Security-Policy',
            "default-src 'self'; script-src 'self'; style-src 'self'; "
            "img-src 'self' data:; connect-src 'self'; frame-ancestors 'none'; "
            "base-uri 'none'; form-action 'none'",
        )
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def _failure(self, error):
        if isinstance(error, FileExistsError):
            self._send(409, {'error': 'Bảng đang được cập nhật. Đợi một chút rồi bấm Làm mới.'})
        elif isinstance(error, PermissionError):
            self._send(423, {'error': 'Excel đang giữ file. Đóng Job_Review.xlsx rồi thử lại.'})
        elif isinstance(error, FileNotFoundError):
            self._send(503, {'error': 'Chưa tìm thấy Job_Review.xlsx trong thư mục dữ liệu đồng bộ.'})
        elif isinstance(error, ValueError):
            message = str(error)
            if 'conflict' in message.lower():
                self._send(409, {'error': 'Dữ liệu đã đổi ở nơi khác. Bấm Làm mới rồi thử lại.'})
            else:
                self._send(422, {'error': message})
        else:
            self._send(500, {'error': 'Chưa đọc/lưu được dữ liệu. Thử lại sau.'})

    def do_GET(self):
        if not self._allowed():
            return self._send(403, {'error': 'Local access only'})
        path = urlsplit(self.path).path
        try:
            if path == '/api/state':
                return self._send(
                    200,
                    {
                        **self.server.store.state(),
                        'runtime': self.server.runtime_info(),
                        'token': self.server.token,
                    },
                )
            if path == '/api/runtime':
                return self._send(200, self.server.runtime_info())
            if path == '/api/agent':
                return self._send(200, self.server.store.snapshot_applications())
            if path == '/api/knowledge':
                return self._send(200, {'version': 'colab-managed', 'documents': [], 'fields': [], 'proposals': []})
            if path.startswith('/api/applications/'):
                parts = [unquote(p) for p in path.split('/')[3:] if p]
                if len(parts) == 1:
                    return self._send(200, self.server.store.get_application_package(parts[0]))
                if len(parts) in (2, 3):
                    uid = parts[0]
                    name = parts[-1]
                    raw = self.server.store.read_application_artifact(uid, name)
                    mime = {
                        '.pdf': 'application/pdf',
                        '.zip': 'application/zip',
                        '.json': 'application/json; charset=utf-8',
                        '.html': 'text/html; charset=utf-8',
                        '.md': 'text/markdown; charset=utf-8',
                    }.get(Path(name).suffix.lower(), 'text/plain; charset=utf-8')
                    return self._send(200, raw, mime, {'Content-Disposition': f'attachment; filename="{uid}-{name}"'})
                return self._send(404, {'error': 'Not found'})
            if path == '/api/health':
                return self._send(200, {'app': 'ai-job-hunter', 'status': 'ok', 'mode': 'snapshot-mirror'})
            if path == '/api/export.xlsx':
                wb_path = self.server.store.folder / self.server.store.workbook_name
                return self._send(
                    200,
                    wb_path.read_bytes(),
                    'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
                    {'Content-Disposition': f'attachment; filename="{self.server.store.workbook_name}"'},
                )
            if path in ASSETS:
                file = self.server.assets / ASSETS[path]
                return self._send(200, file.read_bytes(), MIMES[file.suffix])
            self._send(404, {'error': 'Not found'})
        except Exception as error:
            self._failure(error)

    def do_POST(self):
        if not self._allowed(True):
            return self._send(403, {'error': 'Local request required'})
        path = urlsplit(self.path).path
        if (
            path.startswith('/api/agent/')
            or path.startswith('/api/knowledge/')
            or path.startswith('/api/applications/')
        ):
            return self._send(409, {'error': MIRROR_BLOCKED_MSG})
        return self._send(404, {'error': 'Không có thao tác này.'})

    def do_PATCH(self):
        if not self._allowed(True):
            return self._send(403, {'error': 'Local request required'})
        path = urlsplit(self.path).path
        if not path.startswith('/api/jobs/') or not path.endswith('/feedback'):
            return self._send(404, {'error': 'Not found'})
        try:
            size = int(self.headers.get('Content-Length', '0'))
            if not 0 < size <= 50000:
                return self._send(413, {'error': 'Nội dung quá dài.'})
            body = json.loads(self.rfile.read(size))
            if (
                not isinstance(body, dict)
                or set(body) != {'fields', 'revision'}
                or not isinstance(body['fields'], dict)
            ):
                return self._send(400, {'error': 'Invalid request'})
            uid = unquote(path[len('/api/jobs/'):-len('/feedback')])
            result = self.server.store.save(uid, body['fields'], body['revision'])
            self._send(200, {**result, 'token': self.server.token})
        except Exception as error:
            self._failure(error)

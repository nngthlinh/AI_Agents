"""Run the localhost snapshot mirror dashboard: python scripts/run_dashboard.py --data-dir <dir> [--open]."""
from __future__ import annotations

import argparse
import os
from pathlib import Path
import sys
import webbrowser

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.core.dashboard_server import DashboardServer  # noqa: E402


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--port', type=int, default=8765)
    parser.add_argument(
        '--data-dir',
        type=Path,
        default=Path(os.environ['JOB_HUNTER_DATA_DIR']) if os.environ.get('JOB_HUNTER_DATA_DIR') else None,
        help='Synced Drive directory containing Job_Review.xlsx',
    )
    parser.add_argument('--private-root', type=Path, help='Private runtime root for local mode')
    parser.add_argument('--open', action='store_true')
    parser.add_argument(
        '--mode',
        choices=('local', 'colab-dashboard'),
        default='colab-dashboard',
        help='localhost role; default keeps Colab as the model/API runtime',
    )
    args = parser.parse_args()
    if args.private_root and args.mode != 'local':
        parser.error('--private-root applies to local mode; use --data-dir for synced Colab output.')
    if args.mode == 'colab-dashboard' and args.data_dir is None:
        parser.error('--data-dir (or JOB_HUNTER_DATA_DIR) is required.')
    server = DashboardServer(
        ROOT,
        args.port,
        args.data_dir,
        args.mode,
        private_data_dir=args.private_root,
    )
    url = f'http://127.0.0.1:{server.server_address[1]}'
    print(url, flush=True)
    if args.open:
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == '__main__':
    main()

"""Checkpoint/resume persistence, discovery history, and runtime approval gate."""

from __future__ import annotations

from datetime import datetime, timezone
import json
import os
from pathlib import Path
import tempfile
from typing import Any


class ApprovalGateError(RuntimeError):
    """Raised when live execution is attempted without explicit user approval."""


def _atomic_write_json(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(data, ensure_ascii=False, indent=2) + "\n"
    fd, tmp_name = tempfile.mkstemp(dir=path.parent, prefix=f".{path.stem}-", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(text)
        os.replace(tmp_name, path)
    except Exception:
        if os.path.exists(tmp_name):
            os.unlink(tmp_name)
        raise


class ApprovalGate:
    """Enforces user approval before accessing TEAMSOCLO_API_KEY and running live steps."""

    def __init__(self, state_dir: str | Path):
        self.state_dir = Path(state_dir)
        self.ledger_path = self.state_dir / "approval_ledger.json"

    def record_approval(
        self,
        *,
        run_id: str,
        approved: bool,
        note: str = "",
    ) -> dict[str, Any]:
        payload = {
            "run_id": run_id,
            "approved": bool(approved),
            "note": note,
            "decided_at": datetime.now(timezone.utc).isoformat(),
        }
        _atomic_write_json(self.ledger_path, payload)
        return payload

    def require_approved(self, run_id: str | None = None) -> dict[str, Any]:
        if not self.ledger_path.is_file():
            raise ApprovalGateError(
                "Approval gate not satisfied. User must approve runtime execution before reading Secret."
            )
        data = json.loads(self.ledger_path.read_text(encoding="utf-8"))
        if not data.get("approved"):
            raise ApprovalGateError("Runtime execution was not approved in approval_ledger.json.")
        if run_id and data.get("run_id") not in {run_id, "*"}:
            raise ApprovalGateError(
                f"Approval ledger is for run {data.get('run_id')!r}, not {run_id!r}."
            )
        return data


class DiscoveryHistoryStore:
    """Tracks previously discovered job fingerprints across runs for 500/200 target counting."""

    def __init__(self, state_dir: str | Path):
        self.path = Path(state_dir) / "discovery_history.json"

    def load(self) -> dict[str, Any]:
        if not self.path.is_file():
            return {"run_count": 0, "seen_fingerprints": [], "seen_job_ids": [], "runs": []}
        return json.loads(self.path.read_text(encoding="utf-8"))

    def is_first_run(self) -> bool:
        return int(self.load().get("run_count", 0)) == 0

    def record_run(
        self,
        *,
        run_id: str,
        new_fingerprints: list[str],
        new_job_ids: list[str],
        summary: dict[str, Any],
    ) -> dict[str, Any]:
        data = self.load()
        seen_fp = list(dict.fromkeys([*data.get("seen_fingerprints", []), *new_fingerprints]))
        seen_ids = list(dict.fromkeys([*data.get("seen_job_ids", []), *new_job_ids]))
        runs = list(data.get("runs", []))
        runs.append({"run_id": run_id, **summary})
        updated = {
            "run_count": int(data.get("run_count", 0)) + 1,
            "seen_fingerprints": seen_fp,
            "seen_job_ids": seen_ids,
            "runs": runs,
            "updated_at": datetime.now(timezone.utc).isoformat(),
        }
        _atomic_write_json(self.path, updated)
        return updated


class CheckpointManager:
    """Saves per-stage and per-job progress so interrupted Colab runs can resume cleanly."""

    def __init__(self, output_dir: str | Path):
        self.output_dir = Path(output_dir)
        self.checkpoints_dir = self.output_dir / "checkpoints"
        self.latest_path = self.checkpoints_dir / "latest_run.json"

    def checkpoint_path(self, run_id: str) -> Path:
        return self.checkpoints_dir / f"{run_id}.json"

    def create_or_load(self, run_id: str, *, is_first_run: bool, run_date: str) -> dict[str, Any]:
        path = self.checkpoint_path(run_id)
        if path.is_file():
            return json.loads(path.read_text(encoding="utf-8"))
        state = {
            "run_id": run_id,
            "run_date": run_date,
            "status": "RUNNING",
            "is_first_run": is_first_run,
            "stages": {
                "discovery_done": False,
                "curator_done": False,
                "matcher_done": False,
                "writer_reviewer_done": False,
                "excel_exported": False,
            },
            "discovery_summary": {},
            "discovered_candidates": [],
            "curated_jobs": [],
            "curator_duplicates": [],
            "assessed_jobs": {},  # job_uid -> assessed job dict
            "package_outcomes": {},  # job_uid -> outcome summary dict
            "api_calls": 0,
            "usage_totals": {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0},
            "updated_at": datetime.now(timezone.utc).isoformat(),
        }
        return self.save(state)

    def load(self, run_id: str) -> dict[str, Any]:
        path = self.checkpoint_path(run_id)
        if not path.is_file():
            raise FileNotFoundError(f"Checkpoint not found for run_id={run_id}")
        return json.loads(path.read_text(encoding="utf-8"))

    def load_latest(self) -> dict[str, Any] | None:
        if not self.latest_path.is_file():
            return None
        return json.loads(self.latest_path.read_text(encoding="utf-8"))

    def save(self, state: dict[str, Any]) -> dict[str, Any]:
        state["updated_at"] = datetime.now(timezone.utc).isoformat()
        _atomic_write_json(self.checkpoint_path(state["run_id"]), state)
        _atomic_write_json(self.latest_path, state)
        return state

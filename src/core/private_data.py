"""Resolve the private runtime root and read its versioned application catalog."""

import json
import os
import re
from pathlib import Path, PurePosixPath


ROOT_ENV = "JOB_HUNTER_PRIVATE_ROOT"
CATALOG = Path("application_data/case_catalog.json")
_CASE_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,127}")


def private_root(fallback=None, *, explicit=None):
    """Keep bundled/legacy layouts usable and let an explicit root win."""
    root = explicit if explicit is not None else os.environ.get(ROOT_ENV) or fallback
    if root is None:
        raise ValueError(f"Configure {ROOT_ENV} or pass a private data directory.")
    return Path(root).expanduser().resolve()


def read_catalog(root):
    """Read metadata from an already resolved runtime root."""
    path = private_path(root, CATALOG)
    try:
        catalog = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {"schema_version": 1, "cases": {}}
    except (UnicodeError, ValueError):
        raise ValueError("Invalid private application catalog.") from None
    if (
        not isinstance(catalog, dict)
        or type(catalog.get("schema_version")) is not int
        or catalog["schema_version"] != 1
        or not isinstance(catalog.get("cases"), dict)
        or any(
            not _CASE_ID.fullmatch(uid) or not isinstance(case, dict)
            for uid, case in catalog["cases"].items()
        )
    ):
        raise ValueError("Invalid private application catalog.")
    return catalog

def private_path(root, relative):
    """Resolve a file reference without following paths outside the private root."""
    root = Path(root).resolve()
    if not isinstance(relative, (str, Path)) or not relative or Path(relative).is_absolute():
        raise ValueError("Invalid relative private data path.")
    path = (root / relative).resolve()
    if path == root or not path.is_relative_to(root):
        raise ValueError("Private data path is outside the configured root.")
    return path

def colab_ledger_scope(root, operation):
    scopes = read_catalog(root).get("ledger_scopes", {})
    scope = scopes.get(operation) if isinstance(scopes, dict) else None
    if not isinstance(scope, str):
        raise ValueError("Configure the existing Colab ledger scope in private data.")
    path = PurePosixPath(scope)
    drive = PurePosixPath("/content/drive/MyDrive")
    if path == drive or not path.is_relative_to(drive) or ".." in path.parts or str(path) != scope:
        raise ValueError("Invalid Colab Drive ledger scope in private data.")
    return scope

"""Account persistence for the unified Free Fire tool.

The on-disk format stays a JSON list of ``{"uid", "password"}`` objects so
existing automation keeps reading it. Optional metadata is preserved when
present, but never invented.
"""

from __future__ import annotations

import json
import os
import shutil
import tempfile
from datetime import datetime
from pathlib import Path

_OPTIONAL_FIELDS = ("garena_uid", "game_id", "name", "region", "created_at")


def _normalize_uid(value):
    """Return a non-empty uid string, or None when the value is unusable."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, int):
        return str(value)
    if isinstance(value, str):
        value = value.strip()
        return value or None
    return None


def normalize_account(record):
    """Return a canonical record, or None when uid/password are invalid."""
    if not isinstance(record, dict):
        return None

    uid = _normalize_uid(record.get("uid"))
    password = record.get("password")
    if uid is None or not isinstance(password, str) or not password:
        return None

    normalized = {"uid": uid, "password": password}
    for field in _OPTIONAL_FIELDS:
        value = record.get(field)
        if value is None:
            continue
        if field == "created_at" and hasattr(value, "isoformat"):
            value = value.isoformat()
        value = str(value).strip()
        if value:
            normalized[field] = value
    return normalized


def load_accounts(accounts_path="accounts.json"):
    """Load and normalize the account list; missing file means no accounts."""
    path = Path(accounts_path)
    if not path.exists():
        return []

    try:
        with path.open(encoding="utf-8") as handle:
            data = json.load(handle)
    except json.JSONDecodeError as exc:
        raise ValueError(f"Malformed JSON in {path}: {exc}") from exc

    if not isinstance(data, list):
        raise ValueError(f"Expected a JSON list in {path}, got {type(data).__name__}")

    records = []
    for index, item in enumerate(data):
        record = normalize_account(item)
        if record is None:
            raise ValueError(f"Invalid account record at index {index} in {path}")
        records.append(record)
    return records


def create_backup(accounts_path, backup_dir="backups"):
    """Copy accounts_path to a timestamped file; return its path or None."""
    source = Path(accounts_path)
    if not source.exists():
        return None

    destination_dir = Path(backup_dir)
    destination_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    destination = destination_dir / f"accounts_{stamp}.json"
    shutil.copy2(source, destination)
    return str(destination)


def _write_atomic(records, path):
    """Write JSON to a sibling temp file, then swap it in with os.replace."""
    path.parent.mkdir(parents=True, exist_ok=True)
    handle, temp_path = tempfile.mkstemp(
        prefix=f".{path.name}.", suffix=".tmp", dir=path.parent
    )
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as stream:
            json.dump(records, stream, indent=2, ensure_ascii=False)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temp_path, path)
    except BaseException:
        try:
            os.unlink(temp_path)
        except FileNotFoundError:
            pass
        raise


def merge_accounts(new_accounts, accounts_path="accounts.json", backup_dir="backups"):
    """Append new accounts, skipping duplicate uids; return a summary."""
    path = Path(accounts_path)
    existing = load_accounts(path)
    seen = {record["uid"] for record in existing}

    added = []
    invalid = 0
    skipped = 0
    for item in new_accounts or []:
        record = normalize_account(item)
        if record is None:
            invalid += 1
        elif record["uid"] in seen:
            skipped += 1
        else:
            seen.add(record["uid"])
            added.append(record)

    backup_path = None
    records = existing + added
    if added:
        backup_path = create_backup(path, backup_dir)
        _write_atomic(records, path)

    return {
        "added": len(added),
        "skipped_duplicates": skipped,
        "invalid": invalid,
        "total": len(records),
        "backup_path": backup_path,
    }

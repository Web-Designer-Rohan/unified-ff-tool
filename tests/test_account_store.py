import json
import re
from datetime import datetime
from pathlib import Path

import pytest

from unified_ff import account_store


def _write_json(path, data):
    path.write_text(json.dumps(data), encoding="utf-8")


def _read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def test_load_existing_format_and_normalizes_metadata(tmp_path):
    path = tmp_path / "accounts.json"
    _write_json(
        path,
        [
            {"uid": "3975596788", "password": "ABC"},
            {
                "uid": 3975596789,
                "password": "DEF",
                "garena_uid": 3975596789,
                "name": "Hero",
                "region": "ind",
                "created_at": "2026-01-02T03:04:05",
            },
        ],
    )

    records = account_store.load_accounts(path)

    assert records[0] == {"uid": "3975596788", "password": "ABC"}
    assert records[1] == {
        "uid": "3975596789",
        "password": "DEF",
        "garena_uid": "3975596789",
        "name": "Hero",
        "region": "ind",
        "created_at": "2026-01-02T03:04:05",
    }
    assert account_store.normalize_account(
        {"uid": "1", "password": "p", "created_at": datetime(2026, 1, 2, 3, 4, 5)}
    )["created_at"] == "2026-01-02T03:04:05"


def test_load_missing_and_empty_files_are_clean(tmp_path):
    assert account_store.load_accounts(tmp_path / "missing.json") == []

    empty = tmp_path / "empty.json"
    _write_json(empty, [])
    assert account_store.load_accounts(empty) == []


def test_load_malformed_json_raises_clear_error(tmp_path):
    path = tmp_path / "accounts.json"
    path.write_text("{not json", encoding="utf-8")

    with pytest.raises(ValueError, match="Malformed JSON"):
        account_store.load_accounts(path)

    _write_json(path, {"uid": "1", "password": "p"})
    with pytest.raises(ValueError, match="Expected a JSON list"):
        account_store.load_accounts(path)


def test_create_backup_is_timestamped_and_copies_content(tmp_path):
    source = tmp_path / "accounts.json"
    _write_json(source, [{"uid": "1", "password": "p"}])

    backup = account_store.create_backup(source, backup_dir=tmp_path / "backups")

    assert backup is not None
    backup_path = Path(backup)
    assert backup_path.parent == tmp_path / "backups"
    assert re.fullmatch(r"accounts_\d{8}_\d{6}\.json", backup_path.name)
    assert _read_json(backup_path) == _read_json(source)
    assert account_store.create_backup(
        tmp_path / "missing.json", backup_dir=tmp_path / "backups"
    ) is None


def test_merge_backs_up_before_writing(tmp_path):
    path = tmp_path / "accounts.json"
    _write_json(path, [{"uid": "1", "password": "old"}])

    summary = account_store.merge_accounts(
        [{"uid": "2", "password": "new"}],
        accounts_path=path,
        backup_dir=tmp_path / "backups",
    )

    assert summary["added"] == 1
    assert summary["total"] == 2
    assert summary["backup_path"] is not None
    backup_path = Path(summary["backup_path"])
    assert _read_json(backup_path) == [{"uid": "1", "password": "old"}]
    assert _read_json(path) == [
        {"uid": "1", "password": "old"},
        {"uid": "2", "password": "new"},
    ]
    assert not [p for p in tmp_path.iterdir() if p.name.endswith(".tmp")]


def test_merge_skips_duplicate_uids_without_overwriting(tmp_path):
    path = tmp_path / "accounts.json"
    _write_json(path, [{"uid": "1", "password": "old", "name": "Keep"}])

    summary = account_store.merge_accounts(
        [
            {"uid": "1", "password": "new"},
            {"uid": 1, "password": "newer"},
            {"uid": "2", "password": "p2"},
            {"uid": "2", "password": "p2-again"},
        ],
        accounts_path=path,
        backup_dir=tmp_path / "backups",
    )

    assert summary["added"] == 1
    assert summary["skipped_duplicates"] == 3
    assert summary["invalid"] == 0
    assert summary["total"] == 2
    assert _read_json(path) == [
        {"uid": "1", "password": "old", "name": "Keep"},
        {"uid": "2", "password": "p2"},
    ]


def test_merge_counts_invalid_records_and_handles_missing_target(tmp_path):
    path = tmp_path / "accounts.json"

    summary = account_store.merge_accounts(
        [
            {"uid": "", "password": "x"},
            {"uid": None, "password": "x"},
            {"password": "x"},
            "not-a-record",
            {"uid": "3", "password": ""},
        ],
        accounts_path=path,
        backup_dir=tmp_path / "backups",
    )

    assert summary == {
        "added": 0,
        "skipped_duplicates": 0,
        "invalid": 5,
        "total": 0,
        "backup_path": None,
    }
    assert not path.exists()

    summary = account_store.merge_accounts(
        [{"uid": 3, "password": "p3"}],
        accounts_path=path,
        backup_dir=tmp_path / "backups",
    )

    assert summary["added"] == 1
    assert summary["total"] == 1
    assert summary["backup_path"] is None
    assert _read_json(path) == [{"uid": "3", "password": "p3"}]


def test_merge_uses_atomic_replace_and_leaves_no_temp_file(tmp_path, monkeypatch):
    path = tmp_path / "accounts.json"
    original = [{"uid": "1", "password": "old"}]
    _write_json(path, original)

    def fail_replace(source, destination):
        raise OSError("replace failed")

    monkeypatch.setattr(account_store.os, "replace", fail_replace)

    with pytest.raises(OSError, match="replace failed"):
        account_store.merge_accounts(
            [{"uid": "2", "password": "new"}],
            accounts_path=path,
            backup_dir=tmp_path / "backups",
        )

    assert _read_json(path) == original
    assert not [p for p in tmp_path.iterdir() if p.name.endswith(".tmp")]


def test_merge_malformed_existing_file_raises_and_keeps_file(tmp_path):
    path = tmp_path / "accounts.json"
    path.write_text("[", encoding="utf-8")

    with pytest.raises(ValueError, match="Malformed JSON"):
        account_store.merge_accounts(
            [{"uid": "2", "password": "new"}],
            accounts_path=path,
            backup_dir=tmp_path / "backups",
        )

    assert path.read_text(encoding="utf-8") == "["

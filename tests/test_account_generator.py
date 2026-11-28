import json
from datetime import datetime
from pathlib import Path

import pytest

from tests.mock_garena_http import MockGarenaServer
from unified_ff.account_generator import generate_bulk
from unified_ff.account_store import merge_accounts


def test_generate_bulk_against_mock_server():
    with MockGarenaServer() as server:
        result = generate_bulk(2, region="IND", config=server.settings())

    assert result["attempted"] == 2
    assert result["succeeded"] == 2
    assert result["failed"] == 0
    assert result["rate_limited"] is False
    assert len(result.accounts) == 2
    assert [record["uid"] for record in result.accounts] == [
        "1000000001",
        "1000000002",
    ]

    for index, record in enumerate(result.accounts, start=1):
        assert record["uid"] == record["garena_uid"]
        assert record["game_id"] == str(5_000_000_000 + index)
        assert record["password"].startswith("kaddu_yt_")
        assert record["name"].startswith("kaddu_y")
        assert record["region"] == "IND"
        datetime.fromisoformat(record["created_at"])

    assert server.register_calls == 2
    assert server.token_calls == 2
    assert server.major_calls == 2


@pytest.mark.parametrize("mode", ["429", "1006"])
def test_rate_limit_stops_early_and_keeps_prior_accounts(mode):
    with MockGarenaServer(rate_limit_after=1, rate_limit_mode=mode) as server:
        result = generate_bulk(5, config=server.settings())

    assert result["attempted"] == 2
    assert result["succeeded"] == 1
    assert result["failed"] == 1
    assert result["rate_limited"] is True
    assert len(result.accounts) == 1
    assert result.accounts[0]["uid"] == "1000000001"
    assert server.register_calls == 2
    assert server.token_calls == 1
    assert server.major_calls == 1


def test_generation_failures_are_counted_without_rate_limit():
    with MockGarenaServer(fail_token=True) as server:
        result = generate_bulk(2, config=server.settings())

    assert result["attempted"] == 2
    assert result["succeeded"] == 0
    assert result["failed"] == 2
    assert result["rate_limited"] is False
    assert result.accounts == []


def test_generated_accounts_merge_into_store_with_backup_and_dedup(tmp_path):
    with MockGarenaServer() as server:
        result = generate_bulk(2, config=server.settings())
    assert result["succeeded"] == 2

    accounts_path = tmp_path / "accounts.json"
    existing = [
        {
            "uid": result.accounts[0]["uid"],
            "password": "existing-pass",
            "name": "Existing",
        }
    ]
    accounts_path.write_text(json.dumps(existing), encoding="utf-8")

    summary = merge_accounts(
        result.accounts,
        accounts_path=accounts_path,
        backup_dir=tmp_path / "backups",
    )

    assert summary["added"] == 1
    assert summary["skipped_duplicates"] == 1
    assert summary["invalid"] == 0
    assert summary["total"] == 2
    assert summary["backup_path"] is not None

    backup = Path(summary["backup_path"])
    assert backup.parent == tmp_path / "backups"
    assert json.loads(backup.read_text(encoding="utf-8")) == existing

    merged = json.loads(accounts_path.read_text(encoding="utf-8"))
    assert merged[0] == existing[0]
    assert merged[1]["uid"] == result.accounts[1]["uid"]
    assert merged[1]["game_id"] == result.accounts[1]["game_id"]
    assert merged[1]["name"] == result.accounts[1]["name"]
    assert merged[1]["region"] == "IND"
    assert merged[1]["created_at"] == result.accounts[1]["created_at"]

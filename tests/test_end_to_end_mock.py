"""End-to-end mock workflow: generate, merge, then cycle a team socket."""

import asyncio
import json
from pathlib import Path

from tests.mock_game_tcp import MockGameTcpServer
from tests.mock_garena_http import MockGarenaServer
from unified_ff.account_generator import generate_bulk
from unified_ff.account_store import load_accounts, merge_accounts
from unified_ff.connector import GameSessionConnector
from unified_ff.protocol import decode_message
from unified_ff.team_cycler import TeamSessionCycler


def test_generate_merge_and_team_cycle_against_mocks(tmp_path):
    accounts_path = tmp_path / "accounts.json"
    backup_dir = tmp_path / "backups"

    with MockGarenaServer() as http:
        settings = http.settings(major_login_url=http.url("/MajorLogin"))
        generated = generate_bulk(3, region="IND", config=settings)

        assert generated["succeeded"] == 3
        assert generated["failed"] == 0
        assert generated["rate_limited"] is False

        existing = [
            {
                "uid": generated.accounts[0]["uid"],
                "password": "legacy-password",
                "name": "Legacy",
            }
        ]
        accounts_path.write_text(json.dumps(existing), encoding="utf-8")

        summary = merge_accounts(
            generated.accounts,
            accounts_path=accounts_path,
            backup_dir=backup_dir,
        )

        assert summary["added"] == 2
        assert summary["skipped_duplicates"] == 1
        assert summary["invalid"] == 0
        assert summary["total"] == 3
        assert summary["backup_path"] is not None

        backup = Path(summary["backup_path"])
        assert backup.parent == backup_dir
        assert json.loads(backup.read_text(encoding="utf-8")) == existing

        merged = load_accounts(accounts_path)
        assert merged[0] == existing[0]
        assert [record["uid"] for record in merged] == [
            existing[0]["uid"],
            generated.accounts[1]["uid"],
            generated.accounts[2]["uid"],
        ]

        repeat = merge_accounts(
            generated.accounts,
            accounts_path=accounts_path,
            backup_dir=backup_dir,
        )
        assert repeat["added"] == 0
        assert repeat["skipped_duplicates"] == 3
        assert repeat["backup_path"] is None
        assert load_accounts(accounts_path) == merged

        async def scenario():
            tcp = await MockGameTcpServer().start()
            http.online_ip_port = tcp.online_ip_port
            connectors = [
                GameSessionConnector(
                    record["uid"], record["password"], config=settings
                )
                for record in generated.accounts
            ]
            try:
                metrics = await TeamSessionCycler(
                    connectors,
                    "123456",
                    cycles=2,
                    start_duration=0.05,
                    start_interval=0.005,
                    lobby_wait=0.0,
                ).run()

                assert metrics["cycles_completed"] == 2
                assert metrics["errors"] == 0
                assert metrics["start_packets_sent"] > 0
                assert metrics["stopped_early"] is False

                expected = 2 + 2 + metrics["start_packets_sent"] + 2
                await tcp.wait_for_events(expected)
                assert len(tcp.events) == expected
                assert tcp.connections == 2

                kinds = tcp.event_kinds
                assert kinds.count("startup_auth") == 2
                assert kinds.count("join_team") == 2
                assert kinds.count("leave_squad") == 2
                assert kinds.count("start_match") == metrics["start_packets_sent"]

                joins = [
                    decode_message(event["fields"][2])
                    for event in tcp.events
                    if event["kind"] == "join_team"
                ]
                assert [fields[5] for fields in joins] == [b"123456", b"123456"]

                starts = [
                    decode_message(event["fields"][2])
                    for event in tcp.events
                    if event["kind"] == "start_match"
                ]
                assert all(fields[1] == connectors[0].account_uid for fields in starts)

                leaves = [
                    decode_message(event["fields"][2])
                    for event in tcp.events
                    if event["kind"] == "leave_squad"
                ]
                assert all(fields[1] == connectors[0].account_uid for fields in leaves)

                assert http.major_login_calls == 2
                assert http.get_login_data_calls == 2
            finally:
                for connector in connectors:
                    await connector.close()
                await tcp.close()

        asyncio.run(scenario())

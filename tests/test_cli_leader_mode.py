"""``--leader-mode`` CLI runs against local HTTP/TCP mocks."""

import asyncio
import json

from tests.mock_game_tcp import MockGameTcpServer
from tests.mock_garena_http import MockGarenaServer
from unified_ff.cli import main
from unified_ff.protocol import decode_message


def _write_accounts(path, uids):
    path.write_text(
        json.dumps([{"uid": uid, "password": "pw"} for uid in uids]),
        encoding="utf-8",
    )


async def _wait_until(predicate, timeout=5.0):
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    while not predicate():
        if loop.time() >= deadline:
            raise AssertionError("condition not met in time")
        await asyncio.sleep(0.01)


def test_leader_mode_creates_squad_and_cycles_followers(tmp_path, capsys):
    accounts_path = tmp_path / "accounts.json"
    _write_accounts(accounts_path, ["9001", "9002", "9003"])

    async def scenario():
        tcp = await MockGameTcpServer(squad_code="TEAM777").start()
        try:
            with MockGarenaServer() as http:
                http.online_ip_port = tcp.online_ip_port
                code = await asyncio.to_thread(
                    main,
                    [
                        "--leader-mode",
                        "--leader-account-index",
                        "0",
                        "--refresh-between-cycles",
                        "--accounts-file",
                        str(accounts_path),
                        "--skip-generate",
                        "--cycles",
                        "2",
                        "--start-duration",
                        "0.02",
                        "--start-interval",
                        "0.005",
                        "--lobby-wait",
                        "0",
                        "--auth-base-url",
                        http.base_url,
                        "--login-base-url",
                        http.base_url,
                    ],
                )
                assert code == 0

                await _wait_until(lambda: tcp.event_kinds.count("create_squad") == 2)
                await _wait_until(lambda: tcp.disconnects == 3)
                return tcp.event_kinds, tcp.events
        finally:
            await tcp.close()

    kinds, events = asyncio.run(scenario())
    output = capsys.readouterr()

    assert "leader_team_code=TEAM777" in output.out
    assert "cycles_completed=2" in output.out
    assert "errors=0" in output.out
    # initial squad + refresh, leader leaves on refresh
    assert kinds.count("create_squad") == 2
    assert kinds.count("leave_squad") == 3
    assert kinds.count("startup_auth") == 3
    assert kinds.count("join_team") == 2

    joins = [
        decode_message(event["fields"][2])[5]
        for event in events
        if event["kind"] == "join_team"
    ]
    assert joins == [b"TEAM777", b"TEAM777"]


def test_leader_mode_reuses_code_without_refresh(tmp_path, capsys):
    accounts_path = tmp_path / "accounts.json"
    _write_accounts(accounts_path, ["9001", "9002"])

    async def scenario():
        tcp = await MockGameTcpServer(squad_code="TEAM777").start()
        try:
            with MockGarenaServer() as http:
                http.online_ip_port = tcp.online_ip_port
                code = await asyncio.to_thread(
                    main,
                    [
                        "--leader-mode",
                        "--accounts-file",
                        str(accounts_path),
                        "--skip-generate",
                        "--cycles",
                        "2",
                        "--start-duration",
                        "0.02",
                        "--start-interval",
                        "0.005",
                        "--lobby-wait",
                        "0",
                        "--auth-base-url",
                        http.base_url,
                        "--login-base-url",
                        http.base_url,
                    ],
                )
                assert code == 0
                await _wait_until(lambda: tcp.event_kinds.count("join_team") == 2)
                return tcp.event_kinds
        finally:
            await tcp.close()

    kinds = asyncio.run(scenario())
    output = capsys.readouterr()

    assert "leader_team_code=TEAM777" in output.out
    assert kinds.count("create_squad") == 1
    assert kinds.count("join_team") == 2


def test_leader_mode_reports_missing_squad_code(tmp_path, capsys):
    accounts_path = tmp_path / "accounts.json"
    _write_accounts(accounts_path, ["9001", "9002"])

    async def scenario():
        tcp = await MockGameTcpServer(squad_code=b"\xff\xfe").start()
        try:
            with MockGarenaServer() as http:
                http.online_ip_port = tcp.online_ip_port
                code = await asyncio.to_thread(
                    main,
                    [
                        "--leader-mode",
                        "--accounts-file",
                        str(accounts_path),
                        "--skip-generate",
                        "--auth-base-url",
                        http.base_url,
                        "--login-base-url",
                        http.base_url,
                    ],
                )
                await tcp.wait_for_events(2)
                return code, tcp.event_kinds
        finally:
            await tcp.close()

    code, kinds = asyncio.run(scenario())
    output = capsys.readouterr()

    assert code == 2
    assert "leader could not obtain a squad code" in output.out
    assert "join_team" not in kinds


def test_leader_mode_rejects_out_of_range_index(tmp_path, capsys):
    accounts_path = tmp_path / "accounts.json"
    _write_accounts(accounts_path, ["9001", "9002"])

    code = main(
        [
            "--leader-mode",
            "--leader-account-index",
            "5",
            "--accounts-file",
            str(accounts_path),
            "--skip-generate",
        ]
    )

    output = capsys.readouterr()
    assert code == 2
    assert "leader account index 5 is out of range for 2 accounts" in output.err


def test_leader_mode_rejects_single_account(tmp_path, capsys):
    accounts_path = tmp_path / "accounts.json"
    _write_accounts(accounts_path, ["9001"])

    code = main(
        [
            "--leader-mode",
            "--accounts-file",
            str(accounts_path),
            "--skip-generate",
        ]
    )

    output = capsys.readouterr()
    assert code == 2
    assert "leader mode needs at least one follower account" in output.err


def test_cycling_without_code_or_leader_mode_is_an_error(tmp_path, capsys):
    accounts_path = tmp_path / "accounts.json"
    _write_accounts(accounts_path, ["9001"])

    code = main(
        [
            "--accounts-file",
            str(accounts_path),
            "--skip-generate",
            "--cycles",
            "2",
        ]
    )

    output = capsys.readouterr()
    assert code == 2
    assert "team cycling requires --team-code or --leader-mode" in output.err


def test_cycling_with_no_accounts_is_an_error(tmp_path, capsys):
    code = main(
        [
            "--accounts-file",
            str(tmp_path / "missing.json"),
            "--team-code",
            "654321",
        ]
    )

    output = capsys.readouterr()
    assert code == 2
    assert "no accounts in" in output.err

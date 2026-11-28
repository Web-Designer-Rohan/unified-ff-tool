"""Leader-creates-squad workflow against local mocks."""

import asyncio

from tests.mock_game_tcp import MockGameTcpServer
from tests.mock_garena_http import MockGarenaServer
from unified_ff.config import AES_IV, AES_KEY
from unified_ff.connector import GameSessionConnector
from unified_ff.leader_coordinator import LeaderSquadCoordinator
from unified_ff.protocol import (
    aes_decrypt,
    build_create_squad_packet,
    decode_message,
    encode_message,
    parse_created_squad_code,
)
from unified_ff.team_cycler import TeamSessionCycler


def _payload(packet):
    return decode_message(aes_decrypt(packet[6:], AES_KEY, AES_IV))


def test_create_squad_packet_uses_region_framing():
    for region, prefix in (("IND", "0514"), ("bd", "0519"), ("XX", "0515")):
        packet = build_create_squad_packet(region, AES_KEY, AES_IV)
        assert packet.hex().startswith(prefix)
        fields = _payload(packet)
        assert fields[1] == 1
        assert decode_message(fields[2])[5] == b"en"


def test_parse_created_squad_code_reads_nested_field_or_returns_none():
    nested = encode_message({5: {1: 9001, 31: "TEAM777"}})
    assert parse_created_squad_code(nested) == "TEAM777"
    framed = b"\x05\x15" + len(nested).to_bytes(4, "big") + nested
    assert parse_created_squad_code(framed) == "TEAM777"

    assert parse_created_squad_code(b"") is None
    assert parse_created_squad_code(b"\x00\xffnot a protobuf") is None
    assert parse_created_squad_code(encode_message({5: {1: 9001}})) is None
    assert parse_created_squad_code(encode_message({5: {31: b"\xff\xfe"}})) is None
    assert parse_created_squad_code(encode_message({5: {31: ""}})) is None
    assert parse_created_squad_code(encode_message({5: {31: 123}})) is None


def test_leader_creates_squad_and_followers_join_its_code():
    with MockGarenaServer() as http:
        settings = http.settings(major_login_url=http.url("/MajorLogin"))

        async def scenario():
            tcp = await MockGameTcpServer(squad_code="TEAM777").start()
            http.online_ip_port = tcp.online_ip_port
            leader = GameSessionConnector("9001", "pw", config=settings)
            followers = [
                GameSessionConnector(uid, "pw", config=settings)
                for uid in ("9002", "9003")
            ]
            coordinator = LeaderSquadCoordinator(leader, timeout=1.0)
            try:
                assert await coordinator.create_squad() == "TEAM777"
                assert coordinator.team_code == "TEAM777"
                assert coordinator.code_ready.is_set()
                assert await coordinator.get_team_code() == "TEAM777"

                metrics = await TeamSessionCycler(
                    followers,
                    coordinator,
                    cycles=2,
                    start_duration=0.05,
                    start_interval=0.005,
                    lobby_wait=0.0,
                ).run()

                assert metrics["cycles_completed"] == 2
                assert metrics["errors"] == 0
                assert metrics["start_packets_sent"] > 0

                expected = 2 + 2 * 3 + metrics["start_packets_sent"]
                await tcp.wait_for_events(expected)
                assert len(tcp.events) == expected
                assert tcp.event_kinds.count("create_squad") == 1
                assert tcp.event_kinds.count("startup_auth") == 3
                assert tcp.event_kinds.count("join_team") == 2
                assert tcp.event_kinds.count("leave_squad") == 2

                joins = [
                    decode_message(event["fields"][2])
                    for event in tcp.events
                    if event["kind"] == "join_team"
                ]
                assert [fields[5] for fields in joins] == [b"TEAM777", b"TEAM777"]

                creates = [
                    decode_message(event["fields"][2])
                    for event in tcp.events
                    if event["kind"] == "create_squad"
                ]
                assert creates[0][5] == b"en"

                starts = [
                    event
                    for event in tcp.events
                    if event["kind"] == "start_match"
                ]
                assert len(starts) == metrics["start_packets_sent"]
            finally:
                await leader.close()
                for connector in followers:
                    await connector.close()
                await tcp.close()

        asyncio.run(scenario())


def test_refresh_creates_a_fresh_code_for_the_next_round():
    with MockGarenaServer() as http:
        settings = http.settings(major_login_url=http.url("/MajorLogin"))

        async def scenario():
            tcp = await MockGameTcpServer(squad_code="TEAM777").start()
            http.online_ip_port = tcp.online_ip_port
            leader = GameSessionConnector("9001", "pw", config=settings)
            follower = GameSessionConnector("9002", "pw", config=settings)
            coordinator = LeaderSquadCoordinator(leader, timeout=1.0)
            try:
                assert await coordinator.create_squad() == "TEAM777"
                first = await TeamSessionCycler(
                    follower,
                    coordinator,
                    cycles=1,
                    start_duration=0.02,
                    start_interval=0.005,
                    lobby_wait=0.0,
                ).run()
                assert first["cycles_completed"] == 1

                tcp.squad_code = "TEAM888"
                assert await coordinator.refresh() == "TEAM888"
                assert coordinator.team_code == "TEAM888"

                second = await TeamSessionCycler(
                    follower,
                    coordinator,
                    cycles=1,
                    start_duration=0.02,
                    start_interval=0.005,
                    lobby_wait=0.0,
                ).run()
                assert second["cycles_completed"] == 1

                # leader auth + 2 creates + leader leave; follower auth + 2 joins/leaves
                expected = 9 + (
                    first["start_packets_sent"] + second["start_packets_sent"]
                )
                await tcp.wait_for_events(expected)
                assert len(tcp.events) == expected
                assert tcp.event_kinds.count("create_squad") == 2
                assert tcp.event_kinds.count("leave_squad") == 3  # leader + 2 cycles

                joins = [
                    decode_message(event["fields"][2])[5]
                    for event in tcp.events
                    if event["kind"] == "join_team"
                ]
                assert joins == [b"TEAM777", b"TEAM888"]
            finally:
                await leader.close()
                await follower.close()
                await tcp.close()

        asyncio.run(scenario())


def test_missing_or_malformed_squad_response_yields_no_code():
    with MockGarenaServer() as http:
        settings = http.settings(major_login_url=http.url("/MajorLogin"))

        async def scenario():
            for squad_code in (None, b"\xff\xfe"):
                tcp = await MockGameTcpServer(squad_code=squad_code).start()
                http.online_ip_port = tcp.online_ip_port
                connector = GameSessionConnector("9001", "pw", config=settings)
                coordinator = LeaderSquadCoordinator(connector, timeout=0.1)
                try:
                    assert await coordinator.create_squad() is None
                    assert coordinator.team_code is None
                    assert not coordinator.code_ready.is_set()
                    assert await coordinator.get_team_code(timeout=0.05) is None

                    metrics = await TeamSessionCycler(
                        connector,
                        coordinator,
                        cycles=1,
                        start_duration=0.02,
                        start_interval=0.005,
                        lobby_wait=0.0,
                    ).run()
                    assert metrics["cycles_completed"] == 0
                    assert metrics["errors"] == 1
                    await tcp.wait_for_events(2)
                    assert tcp.event_kinds == ["startup_auth", "create_squad"]
                finally:
                    await connector.close()
                    await tcp.close()

        asyncio.run(scenario())


def test_stop_event_shuts_followers_down_before_any_join():
    with MockGarenaServer() as http:
        settings = http.settings(major_login_url=http.url("/MajorLogin"))

        async def scenario():
            tcp = await MockGameTcpServer(squad_code="TEAM777").start()
            http.online_ip_port = tcp.online_ip_port
            leader = GameSessionConnector("9001", "pw", config=settings)
            follower = GameSessionConnector("9002", "pw", config=settings)
            coordinator = LeaderSquadCoordinator(leader, timeout=1.0)
            stop_event = asyncio.Event()
            try:
                assert await coordinator.create_squad() == "TEAM777"
                stop_event.set()

                metrics = await TeamSessionCycler(
                    follower,
                    coordinator,
                    cycles=3,
                    start_duration=0.02,
                    start_interval=0.005,
                    lobby_wait=0.0,
                    stop_event=stop_event,
                ).run()

                assert metrics["cycles_completed"] == 0
                assert metrics["start_packets_sent"] == 0
                assert metrics["stopped_early"] is True
                await tcp.wait_for_events(2)
                assert tcp.events[1]["kind"] == "create_squad"
                assert "join_team" not in tcp.event_kinds
            finally:
                await leader.close()
                await follower.close()
                await tcp.close()

        asyncio.run(scenario())

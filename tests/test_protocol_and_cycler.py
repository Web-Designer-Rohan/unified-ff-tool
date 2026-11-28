import asyncio

import pytest

from unified_ff.config import AES_IV, AES_KEY, Settings
from unified_ff.connector import (
    AuthenticationError,
    ConnectorError,
    GameSessionConnector,
)
from unified_ff.protocol import (
    LoginData,
    MajorLoginResponse,
    aes_decrypt,
    aes_encrypt,
    build_join_team_packet,
    build_leave_squad_packet,
    build_start_match_packet,
    build_startup_auth_packet,
    decode_message,
    decode_varint,
    encode_message,
    encode_varint,
    parse_login_data,
    parse_major_login_response,
    serialize_major_login,
)
from unified_ff.team_cycler import TeamSessionCycler, run_team_cycle


def _frame_payload(packet):
    hexed = packet.hex()
    if len(hexed) <= 12 or (len(hexed) - 12) % 2:
        raise AssertionError(f"bad frame: {hexed}")
    return bytes.fromhex(hexed[12:])


def _decode_frame(packet):
    return decode_message(aes_decrypt(_frame_payload(packet), AES_KEY, AES_IV))


def _patch_auth(connector):
    async def fake_authenticate():
        connector.major_login = MajorLoginResponse(
            account_uid=9_876_543_210,
            region="IND",
            token="auth-token",
            url="http://unused",
            timestamp=1_700_000_000,
            key=AES_KEY,
            iv=AES_IV,
        )
        connector.login_data = LoginData(
            AccountUID=9_876_543_210,
            Region="IND",
            Online_IP_Port="127.0.0.1:9999",
        )
        connector.account_uid = 9_876_543_210
        connector.region = "IND"
        connector.key = AES_KEY
        connector.iv = AES_IV
        return connector.major_login, connector.login_data

    connector.authenticate = fake_authenticate
    return connector


def test_varint_and_aes_roundtrip():
    for value in (0, 1, 127, 128, 300, 2**32):
        encoded = encode_varint(value)
        assert decode_varint(encoded) == (value, len(encoded))

    payload = b"free fire protocol"
    assert aes_decrypt(aes_encrypt(payload, AES_KEY, AES_IV), AES_KEY, AES_IV) == payload


def test_major_login_serialization_uses_proto_fields():
    payload = serialize_major_login(
        "open-1", "token-1", event_time="2026-01-02 03:04:05"
    )
    fields = decode_message(aes_decrypt(payload, AES_KEY, AES_IV))

    assert fields[3] == b"2026-01-02 03:04:05"
    assert fields[4] == b"free fire"
    assert fields[22] == b"open-1"
    assert fields[29] == b"token-1"
    assert decode_message(fields[25]) == {6: 55, 8: 81}


def test_major_login_and_login_data_response_parsing():
    major_raw = encode_message(
        {
            1: 123456789,
            2: "IND",
            8: "session-token",
            10: "http://login.test",
            21: 1_700_000_000,
            22: b"k" * 16,
            23: b"i" * 16,
        }
    )
    major = parse_major_login_response(major_raw)
    assert major.account_uid == 123456789
    assert major.region == "IND"
    assert major.token == "session-token"
    assert major.url == "http://login.test"
    assert major.timestamp == 1_700_000_000
    assert major.key == b"k" * 16
    assert major.iv == b"i" * 16

    login_raw = encode_message(
        {
            1: 123456789,
            3: "IND",
            4: "Hero",
            14: "127.0.0.1:5000",
            20: 7,
            32: "127.0.0.1:5001",
            55: "clan-data",
        }
    )
    login = parse_login_data(login_raw)
    assert login.AccountUID == 123456789
    assert login.Region == "IND"
    assert login.AccountName == "Hero"
    assert login.online_host == "127.0.0.1"
    assert login.online_port == 5000
    assert login.Clan_ID == 7
    assert login.AccountIP_Port == "127.0.0.1:5001"
    assert login.Clan_Compiled_Data == "clan-data"


@pytest.mark.parametrize("region,prefix", [("IND", "0514"), ("bd", "0519"), ("XX", "0515")])
def test_join_team_packet(region, prefix):
    packet = build_join_team_packet("123456", AES_KEY, AES_IV, region)
    assert packet.hex().startswith(prefix)
    fields = _decode_frame(packet)
    assert fields[1] == 4
    assert decode_message(fields[2])[5] == b"123456"


def test_start_and_leave_packets():
    start = build_start_match_packet(555, AES_KEY, AES_IV, "IND")
    start_fields = _decode_frame(start)
    assert start_fields[1] == 9
    assert decode_message(start_fields[2]) == {1: 555}

    leave = build_leave_squad_packet(555, AES_KEY, AES_IV, "IND")
    leave_fields = _decode_frame(leave)
    assert leave_fields[1] == 7
    assert decode_message(leave_fields[2]) == {1: 555}


def test_startup_auth_packet_framing():
    packet = build_startup_auth_packet(
        1234567890, "auth-token", 1_700_000_000, AES_KEY, AES_IV
    )
    hexed = packet.hex()
    assert hexed.startswith("0115")
    assert format(1234567890, "x") in hexed
    assert format(1_700_000_000, "x") in hexed
    assert len(packet) > 16


class FakeWriter:
    def __init__(self, fail_drain=False):
        self.writes = []
        self.closed = False
        self.fail_drain = fail_drain

    def write(self, data):
        self.writes.append(data)

    async def drain(self):
        if self.fail_drain:
            raise OSError("drain failed")

    def close(self):
        self.closed = True

    async def wait_closed(self):
        pass

    def is_closing(self):
        return self.closed


def test_connector_authenticate_http_flow():
    major_raw = encode_message(
        {
            1: 42,
            2: "IND",
            8: "session",
            10: "http://mock",
            21: 123,
            22: b"k" * 16,
            23: b"i" * 16,
        }
    )
    login_raw = encode_message(
        {1: 42, 3: "IND", 4: "Hero", 14: "127.0.0.1:5000"}
    )

    class FakeResponse:
        def __init__(self, payload=None, content=b""):
            self.status_code = 200
            self._payload = payload
            self.content = content

        def json(self):
            return self._payload

    class FakeSession:
        def __init__(self):
            self.calls = []

        def post(self, url, **kwargs):
            self.calls.append(url)
            if url.endswith("/token"):
                return FakeResponse(
                    {"data": {"access_token": "tok", "open_id": "open"}}
                )
            if url.endswith("/MajorLogin"):
                return FakeResponse(content=major_raw)
            if url.endswith("/GetLoginData"):
                return FakeResponse(content=login_raw)
            raise AssertionError(f"unexpected url: {url}")

    async def scenario():
        session = FakeSession()
        config = Settings(
            token_grant_url="http://mock/token",
            major_login_url="http://mock/MajorLogin",
        )
        connector = GameSessionConnector(
            "uid", "pass", config=config, http_session=session
        )
        major, login = await connector.authenticate()

        assert session.calls == [
            "http://mock/token",
            "http://mock/MajorLogin",
            "http://mock/GetLoginData",
        ]
        assert major.token == "session"
        assert login.Online_IP_Port == "127.0.0.1:5000"
        assert connector.account_uid == 42
        assert connector.region == "IND"
        assert connector.key == b"k" * 16
        assert connector.iv == b"i" * 16

    asyncio.run(scenario())


def test_connector_connect_and_send_lifecycle():
    async def scenario():
        writer = FakeWriter()
        captured = {}

        async def open_connection(host, port):
            captured["address"] = (host, port)
            return object(), writer

        connector = _patch_auth(
            GameSessionConnector("u", "p", open_connection=open_connection)
        )
        await connector.connect()

        assert captured["address"] == ("127.0.0.1", 9999)
        assert connector.connected is True
        assert len(writer.writes) == 1
        assert writer.writes[0].hex().startswith("0115")

        writer.writes.clear()
        await connector.join_team("123")
        await connector.send_start_match(555)
        await connector.leave_squad(555)

        assert [packet.hex()[:4] for packet in writer.writes] == [
            "0514",
            "0514",
            "0514",
        ]
        assert _decode_frame(writer.writes[0])[1] == 4
        assert _decode_frame(writer.writes[1])[1] == 9
        assert _decode_frame(writer.writes[2])[1] == 7

        await connector.close()
        await connector.close()
        assert writer.closed is True
        assert connector.connected is False
        assert connector.writer is None

    asyncio.run(scenario())


def test_connector_write_error_closes_writer():
    async def scenario():
        writer = FakeWriter(fail_drain=True)

        async def open_connection(host, port):
            return object(), writer

        connector = _patch_auth(
            GameSessionConnector("u", "p", open_connection=open_connection)
        )
        with pytest.raises(ConnectorError):
            await connector.connect()

        assert writer.closed is True
        assert connector.connected is False
        assert connector.writer is None

    asyncio.run(scenario())


def test_connector_connect_timeout_is_explicit():
    async def scenario():
        async def slow_connection(host, port):
            await asyncio.sleep(10)

        config = Settings(timeout=0.01)
        connector = _patch_auth(
            GameSessionConnector(
                "u", "p", config=config, open_connection=slow_connection
            )
        )
        with pytest.raises(ConnectorError):
            await connector.connect()

    asyncio.run(scenario())


def test_connector_requires_connection_and_auth_errors_propagate():
    async def scenario():
        connector = GameSessionConnector("u", "p")
        with pytest.raises(ConnectorError):
            await connector.join_team("123")

        async def failing_auth():
            raise AuthenticationError("bad credentials")

        connector.authenticate = failing_auth
        with pytest.raises(AuthenticationError):
            await connector.connect()

    asyncio.run(scenario())


class FakeClock:
    def __init__(self):
        self.now = 0.0

    def time(self):
        return self.now

    async def sleep(self, seconds):
        self.now += seconds


class FakeConnector:
    def __init__(self, name="connector", fail_join=False):
        self.name = name
        self.fail_join = fail_join
        self.connected = False
        self.calls = []

    async def connect(self):
        self.connected = True
        self.calls.append("connect")

    async def join_team(self, team_code):
        self.calls.append(("join", team_code))
        if self.fail_join:
            raise RuntimeError("join failed")

    async def send_start_match(self, target_id=None):
        self.calls.append(("start", target_id))

    async def leave_squad(self, target_id=None):
        self.calls.append(("leave", target_id))


def test_cycler_timing_looping_and_reuse():
    async def scenario():
        clock = FakeClock()
        connector = FakeConnector()
        cycler = TeamSessionCycler(
            connector,
            "TEAM",
            cycles=2,
            start_duration=1.0,
            start_interval=0.4,
            lobby_wait=0.5,
            target_id=77,
            time_fn=clock.time,
            sleep_fn=clock.sleep,
        )
        metrics = await cycler.run()

        assert metrics == {
            "cycles_completed": 2,
            "start_packets_sent": 6,
            "errors": 0,
            "stopped_early": False,
        }
        assert connector.calls.count("connect") == 1
        assert connector.calls == [
            "connect",
            ("join", "TEAM"),
            ("start", 77),
            ("start", 77),
            ("start", 77),
            ("leave", 77),
            ("join", "TEAM"),
            ("start", 77),
            ("start", 77),
            ("start", 77),
            ("leave", 77),
        ]

    asyncio.run(scenario())


def test_cycler_stops_mid_cycle_when_event_is_set():
    async def scenario():
        clock = FakeClock()
        event = asyncio.Event()

        class StopConnector(FakeConnector):
            async def send_start_match(self, target_id=None):
                await super().send_start_match(target_id)
                event.set()

        connector = StopConnector()
        metrics = await run_team_cycle(
            connector,
            "TEAM",
            cycles=3,
            start_duration=5.0,
            start_interval=0.5,
            lobby_wait=5.0,
            stop_event=event,
            time_fn=clock.time,
            sleep_fn=clock.sleep,
        )

        assert metrics == {
            "cycles_completed": 0,
            "start_packets_sent": 1,
            "errors": 0,
            "stopped_early": True,
        }
        assert ("leave", None) not in connector.calls

    asyncio.run(scenario())


def test_cycler_cycles_across_accounts():
    async def scenario():
        clock = FakeClock()
        first = FakeConnector("first")
        second = FakeConnector("second")
        metrics = await run_team_cycle(
            [first, second],
            "TEAM",
            cycles=3,
            start_duration=0.3,
            start_interval=0.2,
            lobby_wait=0.1,
            time_fn=clock.time,
            sleep_fn=clock.sleep,
        )

        assert metrics["cycles_completed"] == 3
        assert metrics["start_packets_sent"] == 6
        assert metrics["errors"] == 0
        assert first.calls.count("connect") == 1
        assert second.calls.count("connect") == 1
        assert first.calls.count(("join", "TEAM")) == 2
        assert second.calls.count(("join", "TEAM")) == 1

    asyncio.run(scenario())


def test_cycler_counts_errors_without_crashing():
    async def scenario():
        clock = FakeClock()
        connector = FakeConnector(fail_join=True)
        metrics = await run_team_cycle(
            connector,
            "TEAM",
            cycles=2,
            start_duration=1.0,
            start_interval=0.1,
            lobby_wait=0.1,
            time_fn=clock.time,
            sleep_fn=clock.sleep,
        )

        assert metrics["cycles_completed"] == 0
        assert metrics["start_packets_sent"] == 0
        assert metrics["errors"] == 2
        assert metrics["stopped_early"] is False

    asyncio.run(scenario())


def test_cycler_cancellation_propagates():
    async def scenario():
        connector = FakeConnector()
        cycler = TeamSessionCycler(
            connector,
            "TEAM",
            cycles=1,
            start_duration=100.0,
            start_interval=10.0,
            lobby_wait=10.0,
        )
        with pytest.raises(asyncio.TimeoutError):
            await asyncio.wait_for(cycler.run(), timeout=0.01)

        assert ("join", "TEAM") in connector.calls
        assert not any(
            call[0] == "leave" for call in connector.calls if isinstance(call, tuple)
        )

    asyncio.run(scenario())

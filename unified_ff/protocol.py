"""Free Fire wire protocol helpers used by the team cycler.

The legacy scripts mix async helpers, hard-coded globals and generated
protobuf modules with incompatible gencode versions. This module keeps the
same wire format but uses plain ``bytes`` and a small hand-written protobuf
codec, so it works with any protobuf runtime (or none at all).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any, Mapping

from Crypto.Cipher import AES
from Crypto.Util.Padding import pad, unpad

from .config import DEFAULT_SETTINGS

BLOCK_SIZE = AES.block_size


# ---------------------------------------------------------------------------
# Varint / protobuf codec
# ---------------------------------------------------------------------------


def encode_varint(value: int) -> bytes:
    if value < 0:
        raise ValueError("varint cannot be negative")
    out = bytearray()
    while True:
        byte = value & 0x7F
        value >>= 7
        if value:
            byte |= 0x80
        out.append(byte)
        if not value:
            return bytes(out)


def decode_varint(data: bytes, offset: int = 0):
    """Return ``(value, next_offset)`` or ``(None, offset)`` if truncated."""
    result = shift = 0
    while offset < len(data):
        byte = data[offset]
        result |= (byte & 0x7F) << shift
        offset += 1
        if not byte & 0x80:
            return result, offset
        shift += 7
    return None, offset


def encode_varint_field(field_number: int, value: int) -> bytes:
    return encode_varint((field_number << 3) | 0) + encode_varint(value)


def encode_length_delimited(field_number: int, value: Any) -> bytes:
    data = value.encode() if isinstance(value, str) else bytes(value)
    return (
        encode_varint((field_number << 3) | 2)
        + encode_varint(len(data))
        + data
    )


def encode_message(fields: Mapping[int, Any]) -> bytes:
    """Encode a flat or nested mapping of field numbers to values."""
    packet = bytearray()
    for field, value in fields.items():
        if isinstance(value, Mapping):
            packet.extend(encode_length_delimited(field, encode_message(value)))
        elif isinstance(value, int) and not isinstance(value, bool):
            packet.extend(encode_varint_field(field, value))
        elif isinstance(value, (str, bytes, bytearray)):
            packet.extend(encode_length_delimited(field, value))
    return bytes(packet)


def decode_message(data: bytes) -> dict[int, Any]:
    """Decode a protobuf message; length-delimited values stay as bytes."""
    result: dict[int, Any] = {}
    offset = 0
    while offset < len(data):
        header, offset = decode_varint(data, offset)
        if header is None:
            break
        field_number, wire_type = header >> 3, header & 0x7
        if wire_type == 0:
            value, offset = decode_varint(data, offset)
            if value is None:
                break
            result[field_number] = value
        elif wire_type == 2:
            length, offset = decode_varint(data, offset)
            if length is None or offset + length > len(data):
                break
            result[field_number] = data[offset : offset + length]
            offset += length
        elif wire_type == 1:
            offset += 8
        elif wire_type == 5:
            offset += 4
        else:
            break
    return result


def decode_protobuf(data: bytes) -> dict[int, Any]:
    """Decode like :func:`decode_message` but render bytes as text/hex."""
    decoded = {}
    for field, value in decode_message(data).items():
        if isinstance(value, bytes):
            try:
                decoded[field] = value.decode("utf-8")
            except UnicodeDecodeError:
                decoded[field] = value.hex()
        else:
            decoded[field] = value
    return decoded


# ---------------------------------------------------------------------------
# AES-CBC
# ---------------------------------------------------------------------------


def aes_encrypt(data: bytes, key: bytes, iv: bytes) -> bytes:
    return AES.new(key, AES.MODE_CBC, iv).encrypt(pad(bytes(data), BLOCK_SIZE))


def aes_decrypt(data: bytes, key: bytes, iv: bytes) -> bytes:
    return unpad(AES.new(key, AES.MODE_CBC, iv).decrypt(bytes(data)), BLOCK_SIZE)


def encrypt_packet(packet_hex: str | bytes, key: bytes, iv: bytes) -> str:
    data = bytes.fromhex(packet_hex) if isinstance(packet_hex, str) else packet_hex
    return aes_encrypt(data, key, iv).hex()


def decrypt_packet(packet_hex: str | bytes, key: bytes, iv: bytes) -> str:
    data = bytes.fromhex(packet_hex) if isinstance(packet_hex, str) else packet_hex
    return aes_decrypt(data, key, iv).hex()


# ---------------------------------------------------------------------------
# MajorLogin / GetLoginData
# ---------------------------------------------------------------------------


@dataclass
class MajorLoginResponse:
    account_uid: int = 0
    region: str = ""
    token: str = ""
    url: str = ""
    timestamp: int = 0
    key: bytes = b""
    iv: bytes = b""


@dataclass
class LoginData:
    AccountUID: int = 0
    Region: str = ""
    AccountName: str = ""
    Online_IP_Port: str = ""
    Clan_ID: int = 0
    AccountIP_Port: str = ""
    Clan_Compiled_Data: str = ""

    @property
    def online_host(self) -> str:
        return self.Online_IP_Port.rsplit(":", 1)[0]

    @property
    def online_port(self) -> int:
        return int(self.Online_IP_Port.rsplit(":", 1)[1])


def _text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, bytes):
        return value.decode("utf-8", "replace")
    return str(value)


def _bytes(value: Any) -> bytes:
    if value is None:
        return b""
    return value if isinstance(value, bytes) else str(value).encode()


def serialize_major_login(
    open_id: str,
    access_token: str,
    settings=None,
    *,
    config=None,
    event_time: str | None = None,
) -> bytes:
    """Build and AES-encrypt the MajorLogin request body."""
    settings = settings or config or DEFAULT_SETTINGS
    fields = {
        3: event_time or str(datetime.now())[:-7],
        4: "free fire",
        5: 1,
        7: "1.132.3",
        8: "Android OS 9 / API-28 (PQ3B.190801.10101846/G9650ZHU2ARC6)",
        9: "Handheld",
        10: "Verizon",
        11: "WIFI",
        12: 1920,
        13: 1080,
        14: "280",
        15: "ARM64 FP ASIMD AES VMH | 2865 | 4",
        16: 3003,
        17: "Adreno (TM) 640",
        18: "OpenGL ES 3.1 v1.46",
        19: "Google|34a7dcdf-a7d5-4cb6-8d7e-3b0e448a0c57",
        20: "223.191.51.89",
        21: "en",
        22: open_id,
        23: "4",
        24: "Handheld",
        25: {6: 55, 8: 81},
        29: access_token,
        30: 1,
        41: "Verizon",
        42: "WIFI",
        57: "7428b253defc164018c604a1ebbfebdf",
        60: 36235,
        61: 31335,
        62: 2519,
        63: 703,
        64: 25010,
        65: 26628,
        66: 32992,
        67: 36235,
        73: 3,
        74: "/data/app/com.dts.freefireth-YPKM8jHEwAJlhpmhDhv5MQ==/lib/arm64",
        76: 1,
        77: "5b892aaabd688e571f688053118a162b|/data/app/com.dts.freefireth-YPKM8jHEwAJlhpmhDhv5MQ==/base.apk",
        78: 3,
        79: 2,
        81: "64",
        83: "2019118695",
        86: "OpenGLES2",
        87: 16383,
        88: 4,
        89: b"FwQVTgUPX1UaUllDDwcWCRBpWA0FUgsvA1snWlBaO1kFYg==",
        92: 13564,
        93: "android",
        94: "KqsHTymw5/5GB23YGniUYN2/q47GATrq7eFeRatf0NkwLKEMQ0PK5BKEk72dPflAxUlEBir6Vtey83XqF593qsl8hwY=",
        95: 110009,
        97: 1,
        98: 1,
        99: "4",
        100: "4",
    }
    return aes_encrypt(encode_message(fields), settings.aes_key, settings.aes_iv)


def parse_major_login_response(data: bytes) -> MajorLoginResponse:
    fields = decode_message(data)
    return MajorLoginResponse(
        account_uid=int(fields.get(1, 0)),
        region=_text(fields.get(2)),
        token=_text(fields.get(8)),
        url=_text(fields.get(10)),
        timestamp=int(fields.get(21, 0)),
        key=_bytes(fields.get(22)),
        iv=_bytes(fields.get(23)),
    )


def parse_login_data(data: bytes) -> LoginData:
    fields = decode_message(data)
    return LoginData(
        AccountUID=int(fields.get(1, 0)),
        Region=_text(fields.get(3)),
        AccountName=_text(fields.get(4)),
        Online_IP_Port=_text(fields.get(14)),
        Clan_ID=int(fields.get(20, 0)),
        AccountIP_Port=_text(fields.get(32)),
        Clan_Compiled_Data=_text(fields.get(55)),
    )


# Aliases matching the legacy function names / likely call sites.
build_major_login_request = serialize_major_login
build_major_login_packet = serialize_major_login
decode_major_login_response = parse_major_login_response
decode_login_data = parse_login_data
parse_get_login_data = parse_login_data


# ---------------------------------------------------------------------------
# Packet builders
# ---------------------------------------------------------------------------


def _region_packet_type(region: str) -> str:
    region = str(region or "").strip().lower()
    if region == "ind":
        return "0514"
    if region == "bd":
        return "0519"
    return "0515"


def _even_hex(value: int) -> str:
    rendered = format(int(value), "x")
    return rendered if len(rendered) % 2 == 0 else "0" + rendered


def frame_packet(packet_type: str, payload: bytes, key: bytes, iv: bytes) -> bytes:
    """Encrypt ``payload`` and prepend the legacy 12-hex-digit header."""
    encrypted = aes_encrypt(payload, key, iv)
    length_hex = format(len(encrypted), "x")
    if len(length_hex) == 1:
        length_hex = "0" + length_hex
    padding = 12 - len(packet_type) - len(length_hex)
    if padding < 0:
        raise ValueError("packet is too large for the legacy header")
    header = packet_type + ("0" * padding) + length_hex
    return bytes.fromhex(header) + encrypted


generate_packet = frame_packet


def build_startup_auth_packet(
    account_uid=None,
    token=None,
    timestamp=None,
    key=None,
    iv=None,
    *,
    target_id=None,
) -> bytes:
    """Build the hand-framed startup authentication packet."""
    if account_uid is None:
        account_uid = target_id
    if account_uid is None or token is None or timestamp is None:
        raise ValueError("account_uid, token and timestamp are required")

    uid_hex = format(int(account_uid), "x")
    zeros = max(0, 16 - len(uid_hex))
    token_bytes = token if isinstance(token, bytes) else token.encode()
    encrypted_token = encrypt_packet(token_bytes.hex(), key, iv)
    return bytes.fromhex(
        "0115"
        + ("0" * zeros)
        + uid_hex
        + _even_hex(int(timestamp))
        + "000000"
        + _even_hex(len(encrypted_token) // 2)
        + encrypted_token
    )


def build_join_team_packet(team_code, key: bytes, iv: bytes, region: str) -> bytes:
    fields = {
        1: 4,
        2: {
            4: bytes.fromhex("01090a0b121920"),
            5: str(team_code),
            6: 6,
            8: 1,
            9: {2: 800, 6: 11, 8: "1.111.1", 9: 5, 10: 1},
        },
    }
    return frame_packet(_region_packet_type(region), encode_message(fields), key, iv)


def build_start_match_packet(
    squad_or_target_id, key: bytes, iv: bytes, region: str
) -> bytes:
    fields = {1: 9, 2: {1: int(squad_or_target_id)}}
    return frame_packet(_region_packet_type(region), encode_message(fields), key, iv)


def build_leave_squad_packet(target_id, key: bytes, iv: bytes, region: str) -> bytes:
    fields = {1: 7, 2: {1: int(target_id)}}
    return frame_packet(_region_packet_type(region), encode_message(fields), key, iv)


def build_create_squad_packet(region: str, key: bytes, iv: bytes) -> bytes:
    """Build the legacy ``OpEnSq`` squad-creation frame."""
    fields = {
        1: 1,
        2: {
            2: "\x01",
            3: 1,
            4: 1,
            5: "en",
            9: 1,
            11: 1,
            13: 1,
            14: {2: 5756, 6: 11, 8: "1.111.5", 9: 2, 10: 4},
        },
    }
    return frame_packet(_region_packet_type(region), encode_message(fields), key, iv)


def _strip_frame(data: bytes) -> bytes | None:
    """Drop a plaintext ``0514``/``0515``/``0519`` frame header."""
    if len(data) < 12 or data[0] != 0x05 or data[1] not in (0x14, 0x15, 0x19):
        return None
    if int.from_bytes(data[2:6], "big") != len(data) - 6:
        return None
    return data[6:]


def _squad_code_from(fields: Mapping[int, Any]) -> str | None:
    squad = fields.get(5)
    nested = decode_message(squad) if isinstance(squad, bytes) else fields
    code = nested.get(31)
    if isinstance(code, bytes):
        try:
            code = code.decode("utf-8")
        except UnicodeDecodeError:
            return None
    if not isinstance(code, str):
        return None
    code = code.strip()
    return code if code and code.isprintable() else None


def parse_created_squad_code(raw_payload: bytes) -> str | None:
    """Read the squad code (legacy ``5.data.31``) from a squad-created response.

    Returns ``None`` when the response is empty, malformed or has no code;
    it never fabricates one.
    """
    if not raw_payload:
        return None
    data = bytes(raw_payload)
    for candidate in (data, _strip_frame(data)):
        if not candidate:
            continue
        try:
            code = _squad_code_from(decode_message(candidate))
        except Exception:
            code = None
        if code:
            return code
    return None

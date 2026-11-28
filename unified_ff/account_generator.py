"""Guest register -> token grant -> MajorRegister flow, without the legacy CLI.

The legacy script's anti-tamper exits, subscription gate, browser openers,
screen clears, and blocking prompts are intentionally absent. The generated
records are shaped for ``AccountStore.merge_accounts``.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import random
import string
import time
from datetime import datetime, timezone
from urllib.parse import urlsplit

import requests
from Crypto.Cipher import AES
from Crypto.Util.Padding import pad

from .config import DEFAULT_SETTINGS, resolve_region


class GenerationResult(dict):
    """Result mapping with attribute access (``result.succeeded``)."""

    __getattr__ = dict.__getitem__


def create_vr(value):
    if value < 0:
        return b""
    out = bytearray()
    while True:
        byte = value & 0x7F
        value >>= 7
        if value:
            byte |= 0x80
        out.append(byte)
        if not value:
            return bytes(out)


def create_variant(field_number, value):
    return create_vr((field_number << 3) | 0) + create_vr(value)


def create_length(field_number, value):
    encoded = value.encode() if isinstance(value, str) else value
    return create_vr((field_number << 3) | 2) + create_vr(len(encoded)) + encoded


def create_proto(fields):
    packet = bytearray()
    for field, value in fields.items():
        if isinstance(value, dict):
            packet.extend(create_length(field, create_proto(value)))
        elif isinstance(value, int):
            packet.extend(create_variant(field, value))
        elif isinstance(value, (str, bytes)):
            packet.extend(create_length(field, value))
    return packet


def decode_varint(data, offset):
    result, shift = 0, 0
    while offset < len(data):
        byte = data[offset]
        result |= (byte & 0x7F) << shift
        offset += 1
        if not (byte & 0x80):
            return result, offset
        shift += 7
    return None, offset


def decode_protobuf(data):
    result, offset, data_len = {}, 0, len(data)
    while offset < data_len:
        header, offset = decode_varint(data, offset)
        if header is None:
            break
        field_number, wire_type = header >> 3, header & 0x7
        if wire_type == 0:
            value, offset = decode_varint(data, offset)
            if value is not None:
                result[field_number] = value
        elif wire_type == 2:
            length, offset = decode_varint(data, offset)
            if length is None:
                break
            value = data[offset : offset + length]
            offset += length
            try:
                result[field_number] = value.decode("utf-8")
            except UnicodeDecodeError:
                result[field_number] = value.hex()
        elif wire_type == 1:
            offset += 8
        elif wire_type == 5:
            offset += 4
        else:
            break
    return result


def aes_encrypt(hex_string, settings=None):
    settings = settings or DEFAULT_SETTINGS
    cipher = AES.new(settings.aes_key, AES.MODE_CBC, settings.aes_iv)
    return cipher.encrypt(pad(bytes.fromhex(hex_string), AES.block_size)).hex()


def generate_password(prefix="kaddu_yt"):
    suffix = "".join(random.choices(string.ascii_lowercase + string.digits, k=4))
    clean = str(prefix).strip().replace(" ", "_")[:10]
    return f"{clean}_{suffix}"


def generate_name(prefix="kaddu_yt"):
    suffix = "".join(random.choices(string.ascii_lowercase + string.digits, k=4))
    clean = str(prefix).strip().replace(" ", "_")[:7]
    return f"{clean}{suffix}"


def _json_body(response):
    try:
        payload = response.json()
    except ValueError:
        return {}
    return payload if isinstance(payload, dict) else {}


def _token_data(payload):
    data = payload.get("data")
    return data if isinstance(data, dict) else payload


def register_account(password, session, settings=None):
    """Return ``(uid, password, rate_limited)``; uid is None on failure."""
    settings = settings or DEFAULT_SETTINGS
    payload = json.dumps(
        {
            "app_id": settings.app_id,
            "client_type": settings.client_type,
            "password": password,
            "source": 2,
            "sdk_version": settings.sdk_version,
        },
        separators=(",", ":"),
    )
    signature = hmac.new(settings.api_key, payload.encode(), hashlib.sha256).hexdigest()
    headers = {
        "User-Agent": f"Dalvik/2.1.0 (Linux; U; Android {random.randint(9, 14)}; SM-G960F)",
        "Authorization": f"Signature {signature}",
        "Content-Type": "application/json; charset=utf-8",
        "Accept": "application/json",
        "Host": urlsplit(settings.guest_register_url).netloc,
        "X-Garena-Timestamp": str(int(time.time())),
    }
    try:
        response = session.post(
            settings.guest_register_url,
            headers=headers,
            data=payload,
            timeout=settings.timeout,
        )
    except requests.RequestException:
        return None, None, False

    if response.status_code == 429:
        return None, None, True
    if response.status_code != 200:
        return None, None, False

    body = _json_body(response)
    if body.get("code") == 1006:
        return None, None, True
    if body.get("code") == 0:
        uid = (body.get("data") or {}).get("uid")
        if uid:
            return str(uid), password, False
    return None, None, False


def get_access_token(uid, password, session, settings=None):
    """Try the JSON token endpoint, then the legacy form fallback."""
    settings = settings or DEFAULT_SETTINGS
    try:
        response = session.post(
            settings.token_grant_url,
            headers={
                "Accept": "application/json",
                "Content-Type": "application/json; charset=utf-8",
                "Host": urlsplit(settings.token_grant_url).netloc,
                "User-Agent": "GarenaMSDK/4.0.44(SM-G965N ;Android 7.1.2;en;US;app 2.133.1 2019118527;)",
            },
            json={
                "client_id": settings.app_id,
                "client_secret": settings.api_key.decode(),
                "client_type": settings.client_type,
                "device_id": "",
                "password": password,
                "response_type": "token",
                "uid": uid,
            },
            timeout=settings.timeout,
        )
        if response.status_code == 200:
            data = _token_data(_json_body(response))
            if data.get("access_token"):
                return data["access_token"], data.get("open_id")
    except requests.RequestException:
        pass

    try:
        response = session.post(
            settings.token_grant_fallback_url,
            headers={
                "Host": urlsplit(settings.token_grant_fallback_url).netloc,
                "User-Agent": f"Dalvik/2.1.0 (Linux; U; Android {random.randint(9, 14)}; SM-G960F)",
                "Content-Type": "application/x-www-form-urlencoded",
            },
            data={
                "uid": uid,
                "password": password,
                "response_type": "token",
                "client_type": str(settings.client_type),
                "client_secret": settings.api_key.decode(),
                "client_id": str(settings.app_id),
            },
            timeout=settings.timeout,
        )
        if response.status_code == 200:
            data = _token_data(_json_body(response))
            return data.get("access_token"), data.get("open_id")
    except requests.RequestException:
        pass
    return None, None


def major_register(access_token, open_id, name, session, settings=None):
    """Return the decoded MajorRegister response, or ``{}`` on failure."""
    settings = settings or DEFAULT_SETTINGS
    keystream = [
        0x30, 0x30, 0x30, 0x32, 0x30, 0x31, 0x37, 0x30, 0x30, 0x30, 0x30, 0x30, 0x32, 0x30, 0x31, 0x37,
        0x30, 0x30, 0x30, 0x30, 0x30, 0x32, 0x30, 0x31, 0x37, 0x30, 0x30, 0x30, 0x30, 0x30, 0x32, 0x30,
    ]
    encoded_open_id = bytes(
        ord(char) ^ keystream[index % len(keystream)]
        for index, char in enumerate(open_id)
    )
    fields = {
        1: name,
        2: access_token,
        3: open_id,
        5: 102000007,
        6: 4,
        7: 1,
        13: 1,
        14: encoded_open_id,
        15: "en",
        16: 2,
        20: "2.133.9",
        21: 1,
        22: settings.ggre_token,
    }
    headers = {
        "Accept": "*/*",
        "Authorization": "Bearer",
        "Content-Type": "application/x-www-form-urlencoded",
        "Host": urlsplit(settings.major_register_url).netloc,
        "ReleaseVersion": settings.release_version,
        "User-Agent": "UnityPlayer/2018.4.12f1 (UnityWebRequest/1.0, libcurl/8.5.0-DEV)",
        "X-GA": "v1 1",
        "X-GA-SV": "1791730008",
        "X-Unity-Version": "2018.4.12f1",
    }

    def post(payload_fields):
        payload = bytes.fromhex(
            aes_encrypt(create_proto(payload_fields).hex(), settings)
        )
        return session.post(
            settings.major_register_url,
            headers=headers,
            data=payload,
            timeout=settings.timeout,
        )

    try:
        response = post(fields)
        if response.status_code == 200:
            decoded = decode_protobuf(response.content)
            if 3 in decoded:
                return decoded
            if 9 in decoded:
                fields[1] = decoded[9]
                alternate = post(fields)
                if alternate.status_code == 200:
                    alternate_decoded = decode_protobuf(alternate.content)
                    if 3 in alternate_decoded:
                        return alternate_decoded
    except requests.RequestException:
        pass
    return {}


def create_account(session, region="IND", name_prefix="kaddu_yt", pass_prefix="kaddu_yt", settings=None):
    """Create one account; return ``(record, rate_limited)``."""
    settings = settings or DEFAULT_SETTINGS
    region_code = resolve_region(region)

    password = generate_password(pass_prefix)
    uid, registered_password, rate_limited = register_account(password, session, settings)
    if rate_limited:
        return None, True
    if not uid:
        return None, False

    password = registered_password
    access_token, open_id = get_access_token(uid, password, session, settings)
    if not access_token or not open_id:
        return None, False

    name = generate_name(name_prefix)
    response = major_register(access_token, open_id, name, session, settings)
    if 3 not in response:
        return None, False

    return {
        "uid": uid,
        "password": password,
        "garena_uid": uid,
        "game_id": str(response[3]),
        "name": str(response.get(9, name)),
        "region": region_code,
        "created_at": datetime.now(timezone.utc).isoformat(),
    }, False


def generate_bulk(
    count,
    region="IND",
    name_prefix="kaddu_yt",
    pass_prefix="kaddu_yt",
    delay_sec=0.0,
    config=None,
    session=None,
):
    """Generate up to ``count`` accounts, stopping cleanly on rate limiting."""
    settings = config or DEFAULT_SETTINGS
    region_code = resolve_region(region)
    delay = settings.batch_delay if delay_sec is None else delay_sec
    total = max(0, int(count))

    owns_session = session is None
    if session is None:
        session = requests.Session()

    accounts = []
    attempted = succeeded = failed = 0
    rate_limited = False
    try:
        for index in range(total):
            attempted += 1
            record, limited = create_account(
                session, region_code, name_prefix, pass_prefix, settings
            )
            if limited:
                rate_limited = True
                failed += 1
                break
            if record is None:
                failed += 1
            else:
                accounts.append(record)
                succeeded += 1
            if delay and index + 1 < total:
                time.sleep(delay)
    finally:
        if owns_session:
            session.close()

    return GenerationResult(
        accounts=accounts,
        attempted=attempted,
        succeeded=succeeded,
        failed=failed,
        rate_limited=rate_limited,
    )

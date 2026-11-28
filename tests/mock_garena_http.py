"""Local stand-in for the three Garena endpoints used by the generator."""

from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs

from Crypto.Cipher import AES
from Crypto.Util.Padding import unpad

from unified_ff.account_generator import decode_protobuf
from unified_ff.config import AES_IV, AES_KEY, Settings
from unified_ff.protocol import encode_message


def _varint(value):
    out = bytearray()
    while True:
        byte = value & 0x7F
        value >>= 7
        if value:
            byte |= 0x80
        out.append(byte)
        if not value:
            return bytes(out)


def _encode_message(fields):
    out = bytearray()
    for field, value in fields.items():
        if isinstance(value, int):
            out.extend(_varint((field << 3) | 0) + _varint(value))
        else:
            data = value.encode() if isinstance(value, str) else value
            out.extend(_varint((field << 3) | 2) + _varint(len(data)) + data)
    return bytes(out)


class _Handler(BaseHTTPRequestHandler):
    def do_POST(self):
        state = self.server.state
        length = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(length)
        state.requests.append((self.path, body))

        if self.path == "/api/v2/oauth/guest:register":
            self._register(body, state)
        elif self.path in (
            "/api/v2/oauth/guest/token:grant",
            "/oauth/guest/token/grant",
        ):
            self._token(body, state)
        elif self.path == "/MajorRegister":
            self._major(body, state)
        elif self.path == "/MajorLogin":
            self._major_login(body, state)
        elif self.path == "/GetLoginData":
            self._get_login_data(body, state)
        else:
            self._send_json(404, {"code": 404})

    def _register(self, body, state):
        state.register_calls += 1
        if (
            state.rate_limit_after is not None
            and state.register_calls > state.rate_limit_after
        ):
            if state.rate_limit_mode == "429":
                self._send_json(429, {"code": 1006, "message": "rate limited"})
            else:
                self._send_json(200, {"code": 1006, "message": "rate limited"})
            return
        if state.fail_register:
            self._send_json(500, {"code": 1})
            return

        state.uid_counter += 1
        uid = str(1_000_000_000 + state.uid_counter)
        state.passwords[uid] = json.loads(body or b"{}").get("password", "")
        self._send_json(200, {"code": 0, "data": {"uid": uid}})

    def _token(self, body, state):
        state.token_calls += 1
        if state.fail_token:
            self._send_json(500, {"code": 1})
            return

        if "json" in self.headers.get("Content-Type", ""):
            payload = json.loads(body or b"{}")
        else:
            payload = {key: values[0] for key, values in parse_qs(body.decode()).items()}
        uid = str(payload.get("uid", ""))
        token = {"access_token": f"token-{uid}", "open_id": f"open-{uid}"}
        if self.path.endswith("token/grant"):
            self._send_json(200, token)
        else:
            self._send_json(200, {"data": token})

    def _major(self, body, state):
        state.major_calls += 1
        if state.fail_major:
            self._send_json(500, {"code": 1})
            return

        try:
            plain = unpad(
                AES.new(AES_KEY, AES.MODE_CBC, AES_IV).decrypt(body), AES.block_size
            )
            name = decode_protobuf(plain).get(1, "Mock")
        except Exception:
            name = "Mock"
        state.names.append(name)
        game_id = 5_000_000_000 + state.major_calls
        self._send_bytes(200, _encode_message({3: game_id, 9: str(name)}))

    def _major_login(self, body, state):
        state.major_login_calls += 1
        if state.fail_major_login:
            self._send_json(500, {"code": 1})
            return
        payload = encode_message(
            {
                1: state.major_login_uid,
                2: "IND",
                8: f"session-token-{state.major_login_calls}",
                10: state.base_url,
                21: 1_700_000_000,
                22: AES_KEY,
                23: AES_IV,
            }
        )
        self._send_bytes(200, payload)

    def _get_login_data(self, body, state):
        state.get_login_data_calls += 1
        if state.fail_login_data:
            self._send_json(500, {"code": 1})
            return
        payload = encode_message(
            {
                1: state.major_login_uid,
                3: "IND",
                4: "MockPlayer",
                14: state.online_ip_port,
                20: 0,
                32: state.online_ip_port,
            }
        )
        self._send_bytes(200, payload)

    def _send_json(self, status, payload):
        self._send_bytes(status, json.dumps(payload).encode(), "application/json")

    def _send_bytes(self, status, data, content_type="application/octet-stream"):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *args):
        pass


class MockGarenaServer:
    """Threaded mock server; use as a context manager or call ``close()``."""

    def __init__(
        self,
        rate_limit_after=None,
        rate_limit_mode="429",
        fail_register=False,
        fail_token=False,
        fail_major=False,
        fail_major_login=False,
        fail_login_data=False,
        major_login_uid=9_876_543_210,
        online_ip_port="127.0.0.1:1",
    ):
        self.rate_limit_after = rate_limit_after
        self.rate_limit_mode = rate_limit_mode
        self.fail_register = fail_register
        self.fail_token = fail_token
        self.fail_major = fail_major
        self.fail_major_login = fail_major_login
        self.fail_login_data = fail_login_data
        self.major_login_uid = major_login_uid
        self.online_ip_port = online_ip_port
        self.register_calls = 0
        self.token_calls = 0
        self.major_calls = 0
        self.major_login_calls = 0
        self.get_login_data_calls = 0
        self.uid_counter = 0
        self.passwords = {}
        self.names = []
        self.requests = []

        self._httpd = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        self._httpd.state = self
        self._thread = threading.Thread(target=self._httpd.serve_forever, daemon=True)
        self._thread.start()

    @property
    def base_url(self):
        host, port = self._httpd.server_address[:2]
        return f"http://{host}:{port}"

    def url(self, path):
        return self.base_url + path

    def settings(self, **overrides):
        values = {
            "guest_register_url": self.url("/api/v2/oauth/guest:register"),
            "token_grant_url": self.url("/api/v2/oauth/guest/token:grant"),
            "token_grant_fallback_url": self.url("/oauth/guest/token/grant"),
            "major_register_url": self.url("/MajorRegister"),
            "timeout": 2.0,
            "batch_delay": 0.0,
        }
        values.update(overrides)
        return Settings(**values)

    def close(self):
        self._httpd.shutdown()
        self._httpd.server_close()
        self._thread.join(timeout=5)

    def __enter__(self):
        return self

    def __exit__(self, *exc_info):
        self.close()

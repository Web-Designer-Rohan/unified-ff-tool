"""Async Free Fire game-session connector.

One connector owns one account's HTTP auth result and one asyncio TCP
connection. There are no module-level writers: every method that sends data
uses this instance's ``writer``.
"""

from __future__ import annotations

import asyncio

import requests

from .account_generator import get_access_token
from .config import DEFAULT_SETTINGS
from .protocol import (
    LoginData,
    MajorLoginResponse,
    build_create_squad_packet,
    build_join_team_packet,
    build_leave_squad_packet,
    build_start_match_packet,
    build_startup_auth_packet,
    parse_login_data,
    parse_major_login_response,
    serialize_major_login,
)


class ConnectorError(RuntimeError):
    """Raised when auth or the TCP session cannot be used."""


class AuthenticationError(ConnectorError):
    """Raised when token grant, MajorLogin or GetLoginData fails."""


class GameSessionConnector:
    def __init__(
        self,
        uid,
        password,
        config=None,
        *,
        settings=None,
        http_session=None,
        session=None,
        open_connection=None,
    ):
        self.uid = str(uid)
        self.password = password
        self.config = config or settings or DEFAULT_SETTINGS
        self.http_session = http_session or session or requests.Session()
        self._open_connection = open_connection or asyncio.open_connection

        self.reader = None
        self.writer = None
        self.connected = False
        self.major_login: MajorLoginResponse | None = None
        self.login_data: LoginData | None = None
        self.account_uid = 0
        self.region = ""
        self.key = b""
        self.iv = b""

    # -- authentication -----------------------------------------------------

    def _headers(self, token=None):
        headers = {
            "User-Agent": "Dalvik/2.1.0 (Linux; U; Android 11; ASUS_Z01QD Build/PI)",
            "Connection": "Keep-Alive",
            "Accept-Encoding": "gzip",
            "Content-Type": "application/x-www-form-urlencoded",
            "Expect": "100-continue",
            "X-Unity-Version": "2018.4.11f1",
            "X-GA": "v1 1",
            "ReleaseVersion": self.config.release_version,
        }
        if token:
            headers["Authorization"] = f"Bearer {token}"
        return headers

    def _post(self, url, data, headers):
        response = self.http_session.post(
            url, data=data, headers=headers, timeout=self.config.timeout
        )
        if response.status_code != 200:
            raise ConnectorError(f"{url} returned HTTP {response.status_code}")
        return response.content

    async def authenticate(self):
        """Run token grant -> MajorLogin -> GetLoginData."""
        access_token, open_id = await asyncio.to_thread(
            get_access_token,
            self.uid,
            self.password,
            self.http_session,
            self.config,
        )
        if not access_token or not open_id:
            raise AuthenticationError("token grant returned no access token/open id")

        payload = serialize_major_login(open_id, access_token, self.config)
        try:
            raw = await asyncio.to_thread(
                self._post,
                self.config.major_login_url,
                payload,
                self._headers(),
            )
        except Exception as exc:
            raise AuthenticationError(f"MajorLogin failed: {exc}") from exc

        major = parse_major_login_response(raw)
        if not major.token or not major.url or not major.key or not major.iv:
            raise AuthenticationError("MajorLogin response is incomplete")

        login_url = f"{major.url.rstrip('/')}/GetLoginData"
        try:
            raw_login = await asyncio.to_thread(
                self._post, login_url, payload, self._headers(major.token)
            )
        except Exception as exc:
            raise AuthenticationError(f"GetLoginData failed: {exc}") from exc
        login = parse_login_data(raw_login)
        if not login.Online_IP_Port:
            raise AuthenticationError("GetLoginData response has no online port")

        self.major_login = major
        self.login_data = login
        self.account_uid = int(major.account_uid or login.AccountUID)
        self.region = major.region or login.Region
        self.key = major.key
        self.iv = major.iv
        return major, login

    # -- TCP session --------------------------------------------------------

    async def connect(self):
        """Authenticate if needed, open the TCP session and send startup auth."""
        if self.connected and self.writer is not None:
            if not getattr(self.writer, "is_closing", lambda: False)():
                return self

        if self.major_login is None or self.login_data is None:
            await self.authenticate()

        host = self.login_data.online_host
        port = self.login_data.online_port
        try:
            self.reader, self.writer = await asyncio.wait_for(
                self._open_connection(host, port), timeout=self.config.timeout
            )
            self.connected = True
            packet = build_startup_auth_packet(
                self.account_uid,
                self.major_login.token,
                self.major_login.timestamp,
                self.key,
                self.iv,
            )
            await self._send(packet)
        except asyncio.CancelledError:
            await self.close()
            raise
        except Exception as exc:
            await self.close()
            if isinstance(exc, ConnectorError):
                raise
            raise ConnectorError(f"connect failed: {exc}") from exc
        return self

    def _require_connected(self):
        if not self.connected or self.writer is None:
            raise ConnectorError("connector is not connected")

    async def _send(self, packet):
        self._require_connected()
        try:
            self.writer.write(packet)
            await asyncio.wait_for(self.writer.drain(), timeout=self.config.timeout)
        except asyncio.CancelledError:
            await self.close()
            raise
        except Exception as exc:
            await self.close()
            if isinstance(exc, ConnectorError):
                raise
            raise ConnectorError(f"send failed: {exc}") from exc

    async def join_team(self, team_code):
        self._require_connected()
        await self._send(
            build_join_team_packet(team_code, self.key, self.iv, self.region)
        )

    async def create_squad(self, region=None):
        self._require_connected()
        await self._send(
            build_create_squad_packet(region or self.region, self.key, self.iv)
        )

    async def send_start_match(self, target_id=None):
        self._require_connected()
        target = self.account_uid if target_id is None else int(target_id)
        await self._send(
            build_start_match_packet(target, self.key, self.iv, self.region)
        )

    async def leave_squad(self, target_id=None):
        self._require_connected()
        target = self.account_uid if target_id is None else int(target_id)
        await self._send(
            build_leave_squad_packet(target, self.key, self.iv, self.region)
        )

    async def close(self):
        """Close the TCP writer once; safe to call repeatedly."""
        writer, self.writer = self.writer, None
        self.reader = None
        self.connected = False
        if writer is None:
            return
        try:
            writer.close()
        except Exception:
            pass
        wait_closed = getattr(writer, "wait_closed", None)
        if wait_closed is not None:
            try:
                await asyncio.wait_for(wait_closed(), timeout=self.config.timeout)
            except Exception:
                pass

    async def __aenter__(self):
        return await self.connect()

    async def __aexit__(self, *exc_info):
        await self.close()

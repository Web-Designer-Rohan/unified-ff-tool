"""Local asyncio TCP server standing in for a Free Fire game socket."""

from __future__ import annotations

import asyncio

from unified_ff.config import AES_IV, AES_KEY
from unified_ff.protocol import (
    aes_decrypt,
    decode_message,
    encode_message,
    frame_packet,
)


class MockGameTcpServer:
    """Accept game-socket clients and record framed packets and events.

    Set ``squad_code`` to make the server answer create-squad frames with a
    squad-created response carrying that code (``None`` stays silent).
    """

    def __init__(self, host="127.0.0.1", squad_code=None):
        self.host = host
        self.squad_code = squad_code
        self.port = 0
        self.packets = []
        self.payloads = []
        self.events = []
        self.event_kinds = []
        self.connections = 0
        self.disconnects = 0
        self._server = None
        self._writers = set()

    @property
    def address(self):
        return self.host, self.port

    @property
    def online_ip_port(self):
        return f"{self.host}:{self.port}"

    async def start(self):
        self._server = await asyncio.start_server(
            self._handle_client, self.host, 0
        )
        self.port = self._server.sockets[0].getsockname()[1]
        return self

    async def close(self):
        if self._server is not None:
            self._server.close()
            await self._server.wait_closed()
            self._server = None
        for writer in list(self._writers):
            writer.close()
            try:
                await writer.wait_closed()
            except Exception:
                pass
        self._writers.clear()

    async def wait_for_events(self, count, timeout=2.0):
        loop = asyncio.get_running_loop()
        deadline = loop.time() + timeout
        while len(self.events) < count:
            if loop.time() >= deadline:
                raise AssertionError(
                    f"only received {len(self.events)}/{count} events: "
                    f"{self.event_kinds}"
                )
            await asyncio.sleep(0.005)
        return self.events

    async def _handle_client(self, reader, writer):
        self.connections += 1
        self._writers.add(writer)
        buffer = b""
        try:
            while True:
                data = await reader.read(4096)
                if not data:
                    break
                buffer += data
                while True:
                    extracted = self._extract_frame(buffer)
                    if extracted is None:
                        break
                    frame, kind = extracted
                    buffer = buffer[len(frame) :]
                    kind = self._record(frame, kind)
                    if kind == "create_squad" and self.squad_code is not None:
                        writer.write(self._squad_created_frame())
                        await writer.drain()
        finally:
            self.disconnects += 1
            self._writers.discard(writer)
            writer.close()
            try:
                await writer.wait_closed()
            except Exception:
                pass

    def _extract_frame(self, buffer):
        if buffer.startswith(b"\x01\x15"):
            size = self._startup_size(buffer)
            return None if size is None else (buffer[:size], "startup_auth")

        if len(buffer) < 6:
            return None
        hexed = buffer.hex()
        try:
            length = int(hexed[4:12], 16)
        except ValueError:
            return None
        total = 6 + length
        if len(buffer) < total:
            return None
        return buffer[:total], "team"

    def _startup_size(self, buffer):
        """Return the auth frame length, or None while it is incomplete.

        Layout: ``0115`` + 8-byte uid + even-hex timestamp + ``000000``
        marker + even-hex ciphertext length + ciphertext (AES blocks).
        """
        # uid is bytes 2..10; scan forward for the first valid marker + length.
        for marker in range(10, len(buffer) - 2):
            if buffer[marker : marker + 3] != b"\x00\x00\x00":
                continue
            for width in (1, 2, 3):
                end = marker + 3 + width
                if end > len(buffer):
                    continue
                declared = int.from_bytes(buffer[marker + 3 : end], "big")
                if declared <= 0 or declared % 16:
                    continue
                total = end + declared
                if total <= len(buffer):
                    return total
        return None

    def _record(self, frame, kind):
        self.packets.append(frame)
        if kind == "startup_auth":
            fields = {}
            event_kind = "startup_auth"
        else:
            try:
                fields = decode_message(aes_decrypt(frame[6:], AES_KEY, AES_IV))
            except Exception:
                fields = {}
            event_kind = {
                1: "create_squad",
                4: "join_team",
                9: "start_match",
                7: "leave_squad",
            }.get(fields.get(1), "team_packet")
        self.payloads.append(fields)
        self.event_kinds.append(event_kind)
        self.events.append(
            {
                "kind": event_kind,
                "type": frame.hex()[:4],
                "fields": fields,
                "raw": frame,
            }
        )
        return event_kind

    def _squad_created_frame(self):
        payload = encode_message(
            {5: {1: 9_876_543_210, 14: "chat0001", 31: self.squad_code}}
        )
        return frame_packet("0515", payload, AES_KEY, AES_IV)

    async def __aenter__(self):
        return await self.start()

    async def __aexit__(self, *exc_info):
        await self.close()

"""Leader session that creates a squad and publishes its team code.

Follower bots read the code from :attr:`LeaderSquadCoordinator.team_code`
(or await :meth:`get_team_code`) instead of receiving it over chat.
"""

from __future__ import annotations

import asyncio

from .config import DEFAULT_SETTINGS
from .protocol import aes_decrypt, parse_created_squad_code


class LeaderSquadCoordinator:
    def __init__(self, connector, *, region=None, timeout=None):
        self.connector = connector
        self.region = region
        self.timeout = timeout
        self.team_code: str | None = None
        self.code_ready = asyncio.Event()

    def _timeout(self) -> float:
        if self.timeout is not None:
            return float(self.timeout)
        config = getattr(self.connector, "config", DEFAULT_SETTINGS)
        return float(getattr(config, "timeout", DEFAULT_SETTINGS.timeout))

    async def _read_squad_code(self) -> str | None:
        """Read one response frame and decrypt its body."""
        reader = self.connector.reader
        timeout = self._timeout()
        header = await asyncio.wait_for(reader.readexactly(6), timeout)
        length = int.from_bytes(header[2:6], "big")
        body = await asyncio.wait_for(reader.readexactly(length), timeout)
        return parse_created_squad_code(
            aes_decrypt(body, self.connector.key, self.connector.iv)
        )

    async def create_squad(self) -> str | None:
        """Connect the leader, create a squad and capture the server's code."""
        self.team_code = None
        self.code_ready.clear()
        await self.connector.connect()
        await self.connector.create_squad(self.region)
        try:
            code = await self._read_squad_code()
        except (asyncio.TimeoutError, asyncio.IncompleteReadError, ValueError):
            code = None
        if code:
            self.team_code = code
            self.code_ready.set()
        return code

    async def refresh(self) -> str | None:
        """Leave the current squad and create a fresh one for the next round."""
        try:
            await self.connector.leave_squad()
        except Exception:
            # Leaving can fail when the squad was never joined; a new one still works.
            pass
        return await self.create_squad()

    async def get_team_code(self, timeout=None) -> str | None:
        """Return the active code, waiting briefly for it if needed."""
        if self.team_code is None:
            wait = self._timeout() if timeout is None else float(timeout)
            try:
                await asyncio.wait_for(self.code_ready.wait(), wait)
            except asyncio.TimeoutError:
                return None
        return self.team_code

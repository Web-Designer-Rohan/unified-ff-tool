"""Join/start/wait/leave team cycling for one or more accounts."""

from __future__ import annotations

import asyncio
import time
from collections.abc import Iterable

from .config import DEFAULT_SETTINGS
from .connector import GameSessionConnector


class CycleMetrics(dict):
    """Metrics mapping with attribute access (``metrics.errors``)."""

    __getattr__ = dict.__getitem__


def _coerce_connectors(value, config):
    if hasattr(value, "join_team"):
        return [value]
    if isinstance(value, dict):
        value = [value]
    elif not isinstance(value, Iterable):
        raise TypeError("expected a connector or an iterable of connectors/accounts")

    connectors = []
    for item in value:
        if hasattr(item, "join_team"):
            connectors.append(item)
        elif isinstance(item, dict):
            connectors.append(
                GameSessionConnector(item["uid"], item["password"], config)
            )
        else:
            raise TypeError(f"unsupported connector/account: {item!r}")
    if not connectors:
        raise ValueError("at least one connector or account is required")
    return connectors


class TeamSessionCycler:
    def __init__(
        self,
        connector,
        team_code,
        *,
        cycles=1,
        start_duration=18.0,
        start_interval=0.2,
        lobby_wait=20.0,
        target_id=None,
        stop_event=None,
        config=None,
        time_fn=None,
        sleep_fn=None,
    ):
        self.connectors = _coerce_connectors(
            connector, config or DEFAULT_SETTINGS
        )
        self.team_code = str(team_code)
        self.cycles = max(0, int(cycles))
        self.start_duration = float(start_duration)
        self.start_interval = float(start_interval)
        self.lobby_wait = float(lobby_wait)
        self.target_id = target_id
        self.stop_event = stop_event
        self._time = time_fn or time.monotonic
        self._sleep = sleep_fn or asyncio.sleep

    def _stopped(self):
        return self.stop_event is not None and self.stop_event.is_set()

    async def _ensure_connected(self, connector):
        if getattr(connector, "connected", None) is True:
            return
        connect = getattr(connector, "connect", None)
        if connect is not None:
            await connect()

    async def _spam_start(self, connector, metrics):
        if self.start_duration <= 0:
            return
        deadline = self._time() + self.start_duration
        while not self._stopped() and self._time() < deadline:
            await connector.send_start_match(self.target_id)
            metrics["start_packets_sent"] += 1
            await self._sleep(self.start_interval)

    async def _wait(self, seconds):
        if seconds <= 0:
            return
        if self.stop_event is None:
            await self._sleep(seconds)
            return
        try:
            await asyncio.wait_for(self.stop_event.wait(), timeout=seconds)
        except asyncio.TimeoutError:
            pass

    async def run(self):
        metrics = CycleMetrics(
            cycles_completed=0,
            start_packets_sent=0,
            errors=0,
            stopped_early=False,
        )
        for index in range(self.cycles):
            if self._stopped():
                metrics["stopped_early"] = True
                break

            connector = self.connectors[index % len(self.connectors)]
            try:
                await self._ensure_connected(connector)
                await connector.join_team(self.team_code)
                await self._spam_start(connector, metrics)
                if self._stopped():
                    metrics["stopped_early"] = True
                    break
                await self._wait(self.lobby_wait)
                if self._stopped():
                    metrics["stopped_early"] = True
                    break
                await connector.leave_squad(self.target_id)
                metrics["cycles_completed"] += 1
            except Exception:
                metrics["errors"] += 1
        return metrics


async def run_team_cycle(connector, team_code, **kwargs):
    """Convenience entry point around :class:`TeamSessionCycler`."""
    return await TeamSessionCycler(connector, team_code, **kwargs).run()

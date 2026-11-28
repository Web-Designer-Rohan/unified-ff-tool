"""Run ``python3 run.py`` as a subprocess against the local mock servers."""

import asyncio
import json
import subprocess
import sys
from pathlib import Path

from tests.mock_game_tcp import MockGameTcpServer
from tests.mock_garena_http import MockGarenaServer

PROJECT_ROOT = Path(__file__).resolve().parent.parent


def test_cli_generate_merge_and_cycle_against_mocks(tmp_path):
    accounts_path = tmp_path / "accounts.json"
    backup_dir = tmp_path / "backups"
    # Same uid the mock hands out first, so the run also exercises dedupe.
    existing = [{"uid": "1000000001", "password": "legacy-password"}]
    accounts_path.write_text(json.dumps(existing), encoding="utf-8")

    async def scenario():
        tcp = await MockGameTcpServer().start()
        try:
            with MockGarenaServer(online_ip_port=tcp.online_ip_port) as http:
                command = [
                    sys.executable,
                    "run.py",
                    "--count",
                    "2",
                    "--region",
                    "IND",
                    "--accounts-file",
                    str(accounts_path),
                    "--backup-dir",
                    str(backup_dir),
                    "--team-code",
                    "654321",
                    "--cycles",
                    "2",
                    "--start-duration",
                    "0.05",
                    "--start-interval",
                    "0.005",
                    "--lobby-wait",
                    "0",
                    "--auth-base-url",
                    http.base_url,
                    "--login-base-url",
                    http.base_url,
                ]
                completed = await asyncio.to_thread(
                    subprocess.run,
                    command,
                    cwd=PROJECT_ROOT,
                    capture_output=True,
                    text=True,
                    timeout=120,
                )

                assert completed.returncode == 0, completed.stderr
                assert "generated=2 failed=0" in completed.stdout
                assert "added=1 skipped_duplicates=1 total=2 backup=" in completed.stdout
                assert "cycles_completed=2" in completed.stdout

                await tcp.wait_for_events(6)
                kinds = tcp.event_kinds
                assert "join_team" in kinds
                assert "start_match" in kinds
                assert "leave_squad" in kinds

                stored = json.loads(accounts_path.read_text(encoding="utf-8"))
                assert stored[0] == existing[0]
                assert len(stored) == 2

                backups = list(backup_dir.glob("accounts_*.json"))
                assert len(backups) == 1
                assert json.loads(backups[0].read_text(encoding="utf-8")) == existing
        finally:
            await tcp.close()

    asyncio.run(scenario())

"""Command-line entry point for account generation and team cycling."""

from __future__ import annotations

import argparse
import asyncio
import sys
from dataclasses import replace

from .account_generator import generate_bulk
from .account_store import load_accounts, merge_accounts
from .config import DEFAULT_SETTINGS
from .connector import ConnectorError, GameSessionConnector
from .leader_coordinator import LeaderSquadCoordinator
from .team_cycler import run_team_cycle


def build_parser():
    parser = argparse.ArgumentParser(
        description="Generate guest accounts and cycle a Free Fire team."
    )
    parser.add_argument(
        "--count",
        "--generate",
        dest="count",
        type=int,
        default=0,
        metavar="N",
        help="number of guest accounts to generate",
    )
    parser.add_argument("--region", default="IND", help="account region (default: IND)")
    parser.add_argument("--name-prefix", default="kaddu_yt")
    parser.add_argument("--pass-prefix", default="kaddu_yt")
    parser.add_argument(
        "--delay", type=float, default=0.0, help="seconds between account registrations"
    )
    parser.add_argument(
        "--accounts-file", default="accounts.json", help="account JSON path"
    )
    parser.add_argument("--backup-dir", default="backups", help="backup directory")
    parser.add_argument(
        "--skip-generate",
        action="store_true",
        help="skip generation and cycle accounts already in --accounts-file",
    )
    parser.add_argument(
        "--team-code", help="team code to join; omit to only generate and merge"
    )
    parser.add_argument(
        "--leader-mode",
        action="store_true",
        help="run the leader account, create a squad and cycle followers on its code",
    )
    parser.add_argument(
        "--leader-account-index",
        type=int,
        default=0,
        metavar="I",
        help="index into the loaded accounts list to use as leader (default: 0)",
    )
    parser.add_argument(
        "--refresh-between-cycles",
        action="store_true",
        help="leave and recreate the leader squad between cycles",
    )
    parser.add_argument("--cycles", type=int, default=1)
    parser.add_argument("--start-duration", type=float, default=18.0)
    parser.add_argument("--start-interval", type=float, default=0.2)
    parser.add_argument("--lobby-wait", type=float, default=20.0)
    parser.add_argument(
        "--auth-base-url", help="override guest register/token grant base URL"
    )
    parser.add_argument(
        "--login-base-url", help="override MajorRegister/MajorLogin base URL"
    )
    return parser


def _settings_from_args(args):
    settings = replace(
        DEFAULT_SETTINGS,
        batch_delay=args.delay,
    )
    if args.auth_base_url:
        auth = args.auth_base_url.rstrip("/")
        settings = replace(
            settings,
            guest_register_url=auth + "/api/v2/oauth/guest:register",
            token_grant_url=auth + "/api/v2/oauth/guest/token:grant",
            token_grant_fallback_url=auth + "/oauth/guest/token/grant",
        )
    if args.login_base_url:
        login = args.login_base_url.rstrip("/")
        settings = replace(
            settings,
            major_register_url=login + "/MajorRegister",
            major_login_url=login + "/MajorLogin",
        )
    return settings


def _connector_for(account, settings):
    return GameSessionConnector(account["uid"], account["password"], config=settings)


async def _close_all(connectors):
    await asyncio.gather(
        *(connector.close() for connector in connectors),
        return_exceptions=True,
    )


async def _cycle(accounts, settings, args):
    connectors = [_connector_for(account, settings) for account in accounts]
    try:
        return await run_team_cycle(
            connectors,
            args.team_code,
            cycles=args.cycles,
            start_duration=args.start_duration,
            start_interval=args.start_interval,
            lobby_wait=args.lobby_wait,
        )
    finally:
        await _close_all(connectors)


async def _leader_cycle(accounts, settings, args):
    leader_account = accounts[args.leader_account_index]
    followers = [
        _connector_for(account, settings)
        for index, account in enumerate(accounts)
        if index != args.leader_account_index
    ]
    leader = _connector_for(leader_account, settings)
    coordinator = LeaderSquadCoordinator(
        leader, region=args.region, timeout=settings.timeout
    )
    try:
        code = await coordinator.create_squad()
        if not code:
            print("leader could not obtain a squad code")
            return None
        print(f"leader_team_code={code}")

        return await run_team_cycle(
            followers,
            coordinator,
            cycles=args.cycles,
            start_duration=args.start_duration,
            start_interval=args.start_interval,
            lobby_wait=args.lobby_wait,
            between_cycles=coordinator.refresh if args.refresh_between_cycles else None,
        )
    finally:
        await _close_all([leader, *followers])


def main(argv=None):
    args = build_parser().parse_args(argv)
    settings = _settings_from_args(args)

    if not args.skip_generate and args.count > 0:
        result = generate_bulk(
            args.count,
            region=args.region,
            name_prefix=args.name_prefix,
            pass_prefix=args.pass_prefix,
            delay_sec=args.delay,
            config=settings,
        )
        print(
            f"generated={result['succeeded']} failed={result['failed']} "
            f"rate_limited={result['rate_limited']}"
        )
        if result.accounts:
            summary = merge_accounts(
                result.accounts,
                accounts_path=args.accounts_file,
                backup_dir=args.backup_dir,
            )
            print(
                f"added={summary['added']} "
                f"skipped_duplicates={summary['skipped_duplicates']} "
                f"total={summary['total']} backup={summary['backup_path']}"
            )

    cycling_requested = (
        args.leader_mode
        or args.team_code is not None
        or (args.skip_generate and args.cycles > 0)
    )
    if not cycling_requested:
        return 0
    if not args.leader_mode and args.team_code is None:
        print(
            "team cycling requires --team-code or --leader-mode",
            file=sys.stderr,
        )
        return 2

    accounts = load_accounts(args.accounts_file)
    if not accounts:
        print(f"no accounts in {args.accounts_file}", file=sys.stderr)
        return 2

    if args.leader_mode:
        if not 0 <= args.leader_account_index < len(accounts):
            print(
                f"leader account index {args.leader_account_index} is out of range "
                f"for {len(accounts)} accounts",
                file=sys.stderr,
            )
            return 2
        if len(accounts) < 2:
            print("leader mode needs at least one follower account", file=sys.stderr)
            return 2

    try:
        if args.leader_mode:
            metrics = asyncio.run(_leader_cycle(accounts, settings, args))
        else:
            metrics = asyncio.run(_cycle(accounts, settings, args))
    except ConnectorError as exc:
        print(f"connection failed: {exc}", file=sys.stderr)
        return 1

    if metrics is None:
        return 2
    print(
        f"cycles_completed={metrics['cycles_completed']} "
        f"start_packets_sent={metrics['start_packets_sent']} "
        f"errors={metrics['errors']} stopped_early={metrics['stopped_early']}"
    )
    return 0

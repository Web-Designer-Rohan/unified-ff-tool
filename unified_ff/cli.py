"""Command-line entry point for account generation and team cycling."""

from __future__ import annotations

import argparse
import asyncio
from dataclasses import replace

from .account_generator import generate_bulk
from .account_store import load_accounts, merge_accounts
from .config import DEFAULT_SETTINGS
from .connector import GameSessionConnector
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


async def _cycle(accounts, settings, args):
    connectors = [
        GameSessionConnector(
            account["uid"], account["password"], config=settings
        )
        for account in accounts
    ]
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
        await asyncio.gather(
            *(connector.close() for connector in connectors),
            return_exceptions=True,
        )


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

    if not args.team_code:
        return 0

    accounts = load_accounts(args.accounts_file)
    if not accounts:
        print(f"no accounts in {args.accounts_file}")
        return 2

    metrics = asyncio.run(_cycle(accounts, settings, args))
    print(
        f"cycles_completed={metrics['cycles_completed']} "
        f"start_packets_sent={metrics['start_packets_sent']} "
        f"errors={metrics['errors']} stopped_early={metrics['stopped_early']}"
    )
    return 0

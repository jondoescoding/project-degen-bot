#!/usr/bin/env python3

from __future__ import annotations

import argparse
import json
import os
import subprocess  # noqa: S404 - fixed systemctl health probe, no shell.
import sys
from pathlib import Path

from degenbot.curve.health import evaluate_monitor_health
from degenbot.curve.monitor import (
    MonitorEventStore,
    TelegramReporter,
    format_telegram_event,
)

DEFAULT_DB_PATH = Path("/root/.config/degenbot/curve_monitor.db")
DEFAULT_KILL_SWITCH_PATH = Path("/root/.config/degenbot/curve_monitor.kill")
DEFAULT_SERVICES = (
    "anvil-mainnet-fork.service",
    "curve-stable-monitor.service",
    "curve-monitor-frontend.service",
)


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Curve monitor health check.")
    parser.add_argument("--db-path", type=Path, default=DEFAULT_DB_PATH)
    parser.add_argument("--kill-switch-file", type=Path, default=DEFAULT_KILL_SWITCH_PATH)
    parser.add_argument("--max-event-age-seconds", type=_positive_int, default=180)
    parser.add_argument("--recent-event-limit", type=_positive_int, default=50)
    parser.add_argument(
        "--service",
        action="append",
        dest="services",
        default=None,
        help="Systemd service to check. Repeatable. Defaults to Curve monitor services.",
    )
    parser.add_argument("--telegram-token", default=None, help="Defaults to $TELEGRAM_BOT_TOKEN.")
    parser.add_argument("--telegram-chat-id", default=None, help="Defaults to $TELEGRAM_CHAT_ID.")
    parser.add_argument("--send-telegram", action="store_true")
    parser.add_argument(
        "--send-telegram-on-attention",
        action="store_true",
        help="Send Telegram only when health is not OK.",
    )
    parser.add_argument("--no-save", action="store_true")
    return parser


def main() -> int:
    args = build_arg_parser().parse_args()
    bot_token = args.telegram_token or os.environ.get("TELEGRAM_BOT_TOKEN")
    chat_id = args.telegram_chat_id or os.environ.get("TELEGRAM_CHAT_ID")
    service_states = read_service_states(tuple(args.services or DEFAULT_SERVICES))
    health = evaluate_monitor_health(
        db_path=args.db_path,
        max_event_age_seconds=args.max_event_age_seconds,
        telegram_enabled=bool(bot_token and chat_id),
        service_states=service_states,
        kill_switch_file=args.kill_switch_file,
        recent_event_limit=args.recent_event_limit,
    )
    record = health.to_record()
    if not args.no_save:
        store = MonitorEventStore(args.db_path)
        store.initialize()
        store.save(record)
    should_send_telegram = args.send_telegram or (args.send_telegram_on_attention and not health.ok)
    if should_send_telegram:
        reporter = TelegramReporter(bot_token=bot_token, chat_id=chat_id)
        reporter.send(format_telegram_event(record))
    sys.stdout.write(json.dumps(record, sort_keys=True) + "\n")
    return 0 if health.ok else 2


def read_service_states(services: tuple[str, ...]) -> dict[str, str]:
    return {service: _read_service_state(service) for service in services}


def _read_service_state(service: str) -> str:
    result = subprocess.run(  # noqa: S603 - service names are direct systemd args.
        ["/usr/bin/systemctl", "is-active", service],
        capture_output=True,
        check=False,
        text=True,
    )
    state = result.stdout.strip() or result.stderr.strip()
    return state or f"exit_{result.returncode}"


def _positive_int(value: str) -> int:
    parsed = int(value)
    if parsed <= 0:
        msg = "value must be greater than zero"
        raise argparse.ArgumentTypeError(msg)
    return parsed


if __name__ == "__main__":
    raise SystemExit(main())

#!/usr/bin/env python3

from __future__ import annotations

import argparse
import json
import os
import sys

from degenbot.curve.telegram import (
    extract_chat_candidates,
    fetch_updates,
    format_chat_candidates,
    send_test_message,
)


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Find Telegram chat IDs for the Curve monitor bot.",
    )
    parser.add_argument("--telegram-token", default=None, help="Defaults to $TELEGRAM_BOT_TOKEN.")
    parser.add_argument(
        "--send-test",
        action="store_true",
        help="Send one fork-labeled test message to the newest discovered chat.",
    )
    parser.add_argument("--json", action="store_true", help="Print machine-readable output.")
    return parser


def main() -> int:
    args = build_arg_parser().parse_args()
    bot_token = args.telegram_token or os.environ.get("TELEGRAM_BOT_TOKEN")
    if not bot_token:
        sys.stderr.write("TELEGRAM_BOT_TOKEN is required.\n")
        return 2

    updates = fetch_updates(bot_token=bot_token)
    candidates = extract_chat_candidates(updates)
    test_result = None
    if args.send_test and candidates:
        test_result = send_test_message(
            bot_token=bot_token,
            chat_id=str(candidates[-1].chat_id),
        )

    if args.json:
        sys.stdout.write(
            json.dumps(
                {
                    "candidates": [candidate.to_record() for candidate in candidates],
                    "test_sent": bool(test_result and test_result.get("ok")),
                },
                sort_keys=True,
            )
            + "\n"
        )
    else:
        sys.stdout.write(format_chat_candidates(candidates) + "\n")
        if test_result is not None:
            status = "sent" if test_result.get("ok") else "failed"
            sys.stdout.write(f"test_message={status}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

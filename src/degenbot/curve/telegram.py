from __future__ import annotations

import json
import urllib.parse
import urllib.request
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True, slots=True)
class TelegramChatCandidate:
    chat_id: int
    chat_type: str
    title: str
    update_id: int

    def to_record(self) -> dict[str, object]:
        return {
            "chat_id": self.chat_id,
            "chat_type": self.chat_type,
            "title": self.title,
            "update_id": self.update_id,
        }


def extract_chat_candidates(payload: dict[str, Any]) -> tuple[TelegramChatCandidate, ...]:
    candidates: dict[int, TelegramChatCandidate] = {}
    for update in payload.get("result", []):
        if not isinstance(update, dict):
            continue
        update_id = int(update.get("update_id", 0))
        for key in ("message", "edited_message", "channel_post", "my_chat_member"):
            event = update.get(key)
            if not isinstance(event, dict):
                continue
            chat = event.get("chat")
            if not isinstance(chat, dict):
                continue
            raw_chat_id = chat.get("id")
            if raw_chat_id is None:
                continue
            chat_id = int(raw_chat_id)
            candidates[chat_id] = TelegramChatCandidate(
                chat_id=chat_id,
                chat_type=str(chat.get("type", "")),
                title=_chat_title(chat),
                update_id=update_id,
            )
    return tuple(sorted(candidates.values(), key=lambda candidate: candidate.update_id))


def format_chat_candidates(candidates: tuple[TelegramChatCandidate, ...]) -> str:
    if not candidates:
        return (
            "No Telegram chat IDs found. Send any message to the bot, then run this command again."
        )
    lines = ["Telegram chat candidates:"]
    lines.extend(
        f"- chat_id={candidate.chat_id} type={candidate.chat_type} title={candidate.title}"
        for candidate in candidates
    )
    return "\n".join(lines)


def fetch_updates(*, bot_token: str, timeout: int = 10) -> dict[str, Any]:
    url = f"https://api.telegram.org/bot{bot_token}/getUpdates"
    with urllib.request.urlopen(url, timeout=timeout) as response:
        return json.loads(response.read().decode("utf-8"))


def send_test_message(*, bot_token: str, chat_id: str, timeout: int = 10) -> dict[str, Any]:
    url = f"https://api.telegram.org/bot{bot_token}/sendMessage"
    payload = urllib.parse.urlencode({
        "chat_id": chat_id,
        "text": "[fork] Curve monitor Telegram delivery test",
        "disable_web_page_preview": "true",
    }).encode()
    request = urllib.request.Request(url, data=payload, method="POST")
    with urllib.request.urlopen(request, timeout=timeout) as response:  # noqa: S310
        return json.loads(response.read().decode("utf-8"))


def _chat_title(chat: dict[str, Any]) -> str:
    for key in ("title", "username", "first_name"):
        value = chat.get(key)
        if value:
            return str(value)
    return "n/a"

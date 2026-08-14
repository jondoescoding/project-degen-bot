from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from pathlib import Path


@dataclass(frozen=True, slots=True)
class CurveMonitorHealth:
    ok: bool
    reason: str
    latest_event_age_seconds: int | None
    latest_event_type: str | None
    latest_event_timestamp: str | None
    recent_error_count: int
    telegram_enabled: bool
    kill_switch_active: bool
    kill_switch_file: str | None
    service_states: dict[str, str]

    def to_record(self) -> dict[str, object]:
        return {
            "event": "curve_monitor_health",
            "timestamp": datetime.now(tz=UTC).isoformat(),
            "mode": "fork",
            "dry_run": True,
            "accepted": self.ok,
            "reason": self.reason,
            "net_profit_raw": 0,
            "latest_event_age_seconds": self.latest_event_age_seconds,
            "latest_event_type": self.latest_event_type,
            "latest_event_timestamp": self.latest_event_timestamp,
            "recent_error_count": self.recent_error_count,
            "telegram_enabled": self.telegram_enabled,
            "kill_switch_active": self.kill_switch_active,
            "kill_switch_file": self.kill_switch_file,
            "service_states": self.service_states,
        }


def evaluate_monitor_health(
    *,
    db_path: Path,
    max_event_age_seconds: int,
    telegram_enabled: bool,
    service_states: dict[str, str],
    kill_switch_file: Path | None = None,
    recent_event_limit: int = 50,
    now: datetime | None = None,
) -> CurveMonitorHealth:
    now = now or datetime.now(tz=UTC)
    latest_event = _load_latest_event(db_path)
    recent_error_count = _count_recent_errors(db_path=db_path, limit=recent_event_limit)
    latest_event_age_seconds: int | None = None
    latest_event_type: str | None = None
    latest_event_timestamp: str | None = None
    reasons: list[str] = []

    if latest_event is None:
        reasons.append("no_events")
    else:
        latest_event_type = str(latest_event["event_type"])
        latest_event_timestamp = str(latest_event["created_at"])
        latest_event_age_seconds = _age_seconds(latest_event_timestamp, now=now)
        if latest_event_age_seconds > max_event_age_seconds:
            reasons.append("stale_events")

    inactive_services = [
        name for name, state in sorted(service_states.items()) if state != "active"
    ]
    if inactive_services:
        reasons.append("inactive_services:" + ",".join(inactive_services))
    if recent_error_count > 0:
        reasons.append("recent_errors")
    kill_switch_active = bool(kill_switch_file and kill_switch_file.exists())
    if kill_switch_active:
        reasons.append("kill_switch_enabled")
    if not telegram_enabled:
        reasons.append("telegram_disabled")

    ok = not any(reason != "telegram_disabled" for reason in reasons)
    reason = "ok" if ok else ";".join(reasons)
    if ok and not telegram_enabled:
        reason = "ok;telegram_disabled"

    return CurveMonitorHealth(
        ok=ok,
        reason=reason,
        latest_event_age_seconds=latest_event_age_seconds,
        latest_event_type=latest_event_type,
        latest_event_timestamp=latest_event_timestamp,
        recent_error_count=recent_error_count,
        telegram_enabled=telegram_enabled,
        kill_switch_active=kill_switch_active,
        kill_switch_file=str(kill_switch_file) if kill_switch_file else None,
        service_states=service_states,
    )


def _load_latest_event(db_path: Path) -> dict[str, object] | None:
    if not db_path.exists():
        return None
    with sqlite3.connect(db_path) as connection:
        row = connection.execute(
            """
            SELECT created_at, event_type
            FROM curve_monitor_events
            ORDER BY id DESC
            LIMIT 1
            """
        ).fetchone()
    if row is None:
        return None
    return {"created_at": row[0], "event_type": row[1]}


def _count_recent_errors(*, db_path: Path, limit: int) -> int:
    if not db_path.exists():
        return 0
    with sqlite3.connect(db_path) as connection:
        rows = connection.execute(
            """
            SELECT payload_json
            FROM curve_monitor_events
            ORDER BY id DESC
            LIMIT ?
            """,
            (limit,),
        ).fetchall()
    count = 0
    for row in rows:
        payload = json.loads(row[0])
        if str(payload.get("event", "")).endswith("_error"):
            count += 1
    return count


def _age_seconds(timestamp: str, *, now: datetime) -> int:
    parsed = datetime.fromisoformat(timestamp)
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return max(0, int((now - parsed).total_seconds()))

from __future__ import annotations

import html
import json
import sqlite3
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import TYPE_CHECKING, override
from urllib.parse import parse_qs, urlparse

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence
    from pathlib import Path


DEFAULT_FRONTEND_HOST = "127.0.0.1"
DEFAULT_FRONTEND_PORT = 8091


@dataclass(frozen=True, slots=True)
class DashboardSettings:
    db_path: Path
    mode: str
    dry_run: bool
    fork_rpc_url: str


def load_monitor_events(db_path: Path, *, limit: int = 100) -> tuple[dict[str, object], ...]:
    if not db_path.exists():
        return ()
    with sqlite3.connect(db_path) as connection:
        rows = connection.execute(
            """
            SELECT id, payload_json
            FROM curve_monitor_events
            ORDER BY id DESC
            LIMIT ?
            """,
            (limit,),
        ).fetchall()
        health_row = connection.execute(
            """
            SELECT id, payload_json
            FROM curve_monitor_events
            WHERE event_type = 'curve_monitor_health'
            ORDER BY id DESC
            LIMIT 1
            """
        ).fetchone()
    rows_by_id = {int(row[0]): row[1] for row in rows}
    if health_row is not None:
        rows_by_id[int(health_row[0])] = health_row[1]
    return tuple(json.loads(payload) for _, payload in sorted(rows_by_id.items(), reverse=True))


def render_dashboard(
    records: Sequence[Mapping[str, object]],
    *,
    settings: DashboardSettings,
    active_view: str = "feed",
) -> str:
    active_view = (
        active_view if active_view in {"feed", "opportunities", "runs", "settings"} else "feed"
    )
    body = {
        "feed": _render_feed(records),
        "opportunities": _render_opportunities(records),
        "runs": _render_runs(records),
        "settings": _render_settings(settings, records=records),
    }[active_view]
    return f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>Curve Monitor</title>
  <style>
    :root {{
      color-scheme: light;
      --bg: #f7f7f5;
      --text: #202124;
      --muted: #6f7478;
      --line: #e2e2de;
      --green: #2fbf71;
      --red: #e25555;
      --amber: #c48a23;
      --ink: #111827;
    }}
    * {{ box-sizing: border-box; }}
    body {{
      margin: 0;
      background: var(--bg);
      color: var(--text);
      font-family: Inter, ui-sans-serif, system-ui, -apple-system, BlinkMacSystemFont,
        "Segoe UI", sans-serif;
      font-size: 14px;
      line-height: 1.45;
    }}
    .shell {{
      display: grid;
      grid-template-columns: 156px minmax(0, 720px);
      gap: 48px;
      max-width: 1040px;
      margin: 0 auto;
      padding: 52px 24px;
    }}
    nav {{
      padding-top: 84px;
      color: var(--muted);
    }}
    nav a {{
      display: flex;
      align-items: center;
      gap: 9px;
      color: inherit;
      text-decoration: none;
      padding: 7px 0;
    }}
    nav a.active {{ color: var(--ink); font-weight: 650; }}
    .icon {{
      width: 18px;
      height: 18px;
      border-radius: 50%;
      display: inline-flex;
      align-items: center;
      justify-content: center;
      background: #1f2933;
      color: #fff;
      font-size: 10px;
      flex: 0 0 auto;
    }}
    main {{ max-width: 720px; }}
    header {{ margin-bottom: 28px; }}
    h1 {{
      font-size: 24px;
      line-height: 1.1;
      margin: 0 0 4px;
      letter-spacing: 0;
    }}
    .subtitle {{ color: var(--muted); font-size: 13px; }}
    .tabs {{
      display: flex;
      gap: 18px;
      border-bottom: 1px solid var(--line);
      margin-bottom: 24px;
    }}
    .tabs a {{
      color: var(--muted);
      text-decoration: none;
      padding: 0 0 9px;
      font-size: 13px;
    }}
    .tabs a.active {{
      color: var(--ink);
      border-bottom: 2px solid var(--green);
      font-weight: 650;
    }}
    .summary {{
      display: flex;
      gap: 8px;
      flex-wrap: wrap;
      margin-bottom: 28px;
    }}
    .pill {{
      border: 1px solid var(--line);
      padding: 4px 7px;
      border-radius: 4px;
      color: var(--muted);
      background: #fff;
      font-size: 12px;
    }}
    .entry {{
      display: grid;
      grid-template-columns: 12px minmax(0, 1fr);
      gap: 12px;
      padding: 13px 0;
      border-bottom: 1px solid var(--line);
    }}
    .dot {{
      width: 7px;
      height: 7px;
      border-radius: 50%;
      margin-top: 7px;
      background: var(--muted);
    }}
    .dot.accepted {{ background: var(--green); }}
    .dot.rejected {{ background: var(--amber); }}
    .dot.error {{ background: var(--red); }}
    .entry-title {{
      display: flex;
      justify-content: space-between;
      gap: 16px;
      font-weight: 650;
      color: var(--ink);
    }}
    .entry-time {{
      color: var(--muted);
      font-weight: 400;
      font-size: 12px;
      white-space: nowrap;
    }}
    .entry-meta {{
      color: var(--muted);
      margin-top: 3px;
      overflow-wrap: anywhere;
    }}
    .empty {{
      color: var(--muted);
      border-top: 1px solid var(--line);
      padding-top: 16px;
    }}
    @media (max-width: 760px) {{
      .shell {{ display: block; padding: 28px 18px; }}
      nav {{ padding-top: 0; margin-bottom: 24px; display: flex; gap: 14px; overflow-x: auto; }}
      nav a {{ white-space: nowrap; }}
    }}
  </style>
</head>
<body>
  <div class="shell">
    <nav>{_render_nav(active_view)}</nav>
    <main>
      <header>
        <h1>Curve Monitor</h1>
        <div class="subtitle">Dry-run stablecoin arbitrage feed</div>
      </header>
      {_render_tabs(active_view)}
      {_render_summary(records)}
      {body}
    </main>
  </div>
</body>
</html>"""


def run_dashboard_server(
    *,
    db_path: Path,
    host: str = DEFAULT_FRONTEND_HOST,
    port: int = DEFAULT_FRONTEND_PORT,
    mode: str = "fork",
    dry_run: bool = True,
    fork_rpc_url: str = "http://127.0.0.1:8545",
) -> None:
    settings = DashboardSettings(
        db_path=db_path,
        mode=mode,
        dry_run=dry_run,
        fork_rpc_url=fork_rpc_url,
    )

    class Handler(BaseHTTPRequestHandler):
        @override
        def do_GET(self) -> None:
            parsed_url = urlparse(self.path)
            if parsed_url.path == "/api/events":
                records = load_monitor_events(db_path)
                payload = json.dumps({"events": records}, sort_keys=True).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)
                return
            if parsed_url.path not in {"/", "/index.html"}:
                self.send_error(404)
                return
            query = parse_qs(parsed_url.query)
            view = query.get("view", ["feed"])[0]
            records = load_monitor_events(db_path)
            payload = render_dashboard(records, settings=settings, active_view=view).encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        @override
        def log_message(self, _format: str, *_args: object) -> None:
            return

    server = ThreadingHTTPServer((host, port), Handler)
    server.serve_forever()


def _render_nav(active_view: str) -> str:
    items = (
        ("feed", "F", "Feed"),
        ("opportunities", "O", "Opportunities"),
        ("runs", "R", "Runs"),
        ("settings", "S", "Settings"),
    )
    return "".join(
        f'<a class="{_active(active_view, view)}" href="/?view={view}">'
        f'<span class="icon">{icon}</span>{label}</a>'
        for view, icon, label in items
    )


def _render_tabs(active_view: str) -> str:
    items = ("feed", "opportunities", "runs", "settings")
    links = "".join(
        f'<a class="{_active(active_view, item)}" href="/?view={item}">{item.title()}</a>'
        for item in items
    )
    return f'<div class="tabs">{links}</div>'


def _render_summary(records: Sequence[Mapping[str, object]]) -> str:
    accepted = sum(
        1
        for record in records
        if record.get("event") == "curve_monitor_candidate" and record.get("accepted")
    )
    rejected = sum(
        1
        for record in records
        if record.get("event") == "curve_monitor_candidate" and not record.get("accepted")
    )
    runs = sum(1 for record in records if _is_run_event(record))
    errors = sum(1 for record in records if str(record.get("event", "")).endswith("_error"))
    latest = html.escape(str(records[0].get("timestamp", "none"))) if records else "none"
    health = _latest_health(records)
    health_label = _health_label(health)
    kill_switch_label = _kill_switch_label(health)
    telegram_label = _telegram_label(health)
    return (
        '<div class="summary">'
        f'<span class="pill">health {health_label}</span>'
        f'<span class="pill">kill switch {kill_switch_label}</span>'
        f'<span class="pill">telegram {telegram_label}</span>'
        f'<span class="pill">{accepted} accepted</span>'
        f'<span class="pill">{rejected} rejected</span>'
        f'<span class="pill">{runs} runs</span>'
        f'<span class="pill">{errors} errors</span>'
        f'<span class="pill">latest {latest}</span>'
        "</div>"
    )


def _render_feed(records: Sequence[Mapping[str, object]]) -> str:
    if not records:
        return '<div class="empty">No monitor events yet.</div>'
    return "".join(_render_entry(record) for record in records)


def _render_opportunities(records: Sequence[Mapping[str, object]]) -> str:
    candidates = [record for record in records if record.get("event") == "curve_monitor_candidate"]
    if not candidates:
        return '<div class="empty">No candidate opportunities yet.</div>'
    return "".join(_render_entry(record) for record in candidates)


def _render_runs(records: Sequence[Mapping[str, object]]) -> str:
    runs = [record for record in records if _is_run_event(record)]
    if not runs:
        return '<div class="empty">No simulation or execution runs yet.</div>'
    return "".join(_render_entry(record) for record in runs)


def _render_settings(
    settings: DashboardSettings,
    *,
    records: Sequence[Mapping[str, object]],
) -> str:
    health = _latest_health(records)
    rows = (
        ("mode", settings.mode),
        ("dry-run", str(settings.dry_run).lower()),
        ("fork RPC", settings.fork_rpc_url),
        ("database", str(settings.db_path)),
        ("real execution", "disabled"),
        ("transaction runner", "fork-only; requires simulation_passed"),
        ("health", _health_label(health)),
        ("kill switch", _kill_switch_label(health)),
        ("telegram", _telegram_label(health)),
    )
    return "".join(
        '<div class="entry"><span class="dot"></span><div>'
        f'<div class="entry-title"><span>{html.escape(label)}</span></div>'
        f'<div class="entry-meta">{html.escape(value)}</div>'
        "</div></div>"
        for label, value in rows
    )


def _render_entry(record: Mapping[str, object]) -> str:
    status = "accepted" if record.get("accepted") else "rejected"
    if str(record.get("event", "")).endswith("_error"):
        status = "error"
    title = _entry_title(record)
    time = html.escape(str(record.get("timestamp", "")))
    meta = _entry_meta(record)
    return (
        f'<div class="entry"><span class="dot {status}"></span><div>'
        f'<div class="entry-title"><span>{title}</span><span class="entry-time">{time}</span></div>'
        f'<div class="entry-meta">{meta}</div>'
        "</div></div>"
    )


def _entry_title(record: Mapping[str, object]) -> str:
    event = str(record.get("event", "event")).replace("_", " ")
    mode = str(record.get("mode", "fork"))
    reason = str(record.get("reason", ""))
    return html.escape(f"{event} [{mode}] {reason}".strip())


def _entry_meta(record: Mapping[str, object]) -> str:
    if record.get("event") == "curve_monitor_health":
        return _health_meta(record)
    if record.get("event") == "curve_transaction_attempt":
        return _transaction_attempt_meta(record)
    if record.get("event") == "curve_fork_simulation":
        return _simulation_meta(record)
    route = _route_label(record)
    gross = record.get("gross_profit", "n/a")
    net = record.get("net_profit_raw", "n/a")
    return html.escape(f"route {route} | gross {gross} | net {net}")


def _route_label(record: Mapping[str, object]) -> str:
    route = record.get("route", [])
    if not isinstance(route, list) or not route:
        return "n/a"
    names = [
        str(hop.get("pool_name") or hop.get("pool_address"))
        for hop in route
        if isinstance(hop, dict)
    ]
    return " -> ".join(names) if names else "n/a"


def _is_run_event(record: Mapping[str, object]) -> bool:
    event = str(record.get("event", ""))
    return (
        event
        in {
            "curve_monitor_started",
            "curve_monitor_stopped",
            "curve_transaction_attempt",
        }
        or "simulation" in event
        or "executed" in event
    )


def _simulation_meta(record: Mapping[str, object]) -> str:
    route = _route_label(record)
    net = record.get("net_profit_raw", "n/a")
    payload_status = (
        "payload supported" if record.get("executor_payload_supported") else "payload unsupported"
    )
    return html.escape(f"route {route} | net {net} | {payload_status}")


def _transaction_attempt_meta(record: Mapping[str, object]) -> str:
    runner_result = record.get("runner_result", {})
    if not isinstance(runner_result, dict):
        runner_result = {}
    route = _route_label(record)
    status = record.get("runner_status", record.get("reason", "n/a"))
    receipt = runner_result.get("receipt_status", record.get("receipt_status", "n/a"))
    tx_hash = runner_result.get("transaction_hash") or record.get("transaction_hash") or "n/a"
    source_event_id = record.get("source_event_id", "n/a")
    broadcast = str(record.get("broadcast", False)).lower()
    return html.escape(
        " | ".join((
            f"route {route}",
            f"source {source_event_id}",
            f"status {status}",
            f"broadcast {broadcast}",
            f"receipt {receipt}",
            f"tx {tx_hash}",
            "real execution disabled",
        ))
    )


def _latest_health(records: Sequence[Mapping[str, object]]) -> Mapping[str, object] | None:
    return next(
        (record for record in records if record.get("event") == "curve_monitor_health"),
        None,
    )


def _health_label(record: Mapping[str, object] | None) -> str:
    if record is None:
        return "unknown"
    return "ok" if record.get("accepted") else "attention"


def _kill_switch_label(record: Mapping[str, object] | None) -> str:
    if record is None:
        return "unknown"
    return "active" if record.get("kill_switch_active") else "inactive"


def _telegram_label(record: Mapping[str, object] | None) -> str:
    if record is None:
        return "unknown"
    return "enabled" if record.get("telegram_enabled") else "disabled"


def _health_meta(record: Mapping[str, object]) -> str:
    return html.escape(
        " | ".join((
            f"reason {record.get('reason', 'n/a')}",
            f"latest {record.get('latest_event_type', 'n/a')}",
            f"age {record.get('latest_event_age_seconds', 'n/a')}s",
            f"kill switch {_kill_switch_label(record)}",
            f"telegram {_telegram_label(record)}",
        ))
    )


def _active(active_view: str, view: str) -> str:
    return "active" if active_view == view else ""

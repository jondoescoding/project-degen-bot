from __future__ import annotations

import json
import sqlite3
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from datetime import UTC, datetime
from decimal import Decimal
from typing import TYPE_CHECKING

from web3 import Web3

from degenbot.curve.discovery import CurveMetaRegistryDiscovery
from degenbot.curve.quote_watcher import configure_web3, parse_token_quantity
from degenbot.curve.route_scanner import (
    CurveRouteScannerConfig,
    OnChainCurveRouteQuoter,
    RouteScanResult,
    build_token_graph,
    evaluate_route,
    find_two_hop_cycles,
)
from degenbot.erc20 import Erc20TokenManager
from degenbot.logging import logger

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping
    from pathlib import Path


BASIS_POINT_SCALE = 10_000
SQLITE_INT64_MIN = -(2**63)
SQLITE_INT64_MAX = 2**63 - 1
DEFAULT_STABLECOINS = {
    "DAI": Web3.to_checksum_address("0x6B175474E89094C44Da98b954EedeAC495271d0F"),
    "USDC": Web3.to_checksum_address("0xA0b86991c6218b36c1d19D4a2e9Eb0cE3606eB48"),
    "USDT": Web3.to_checksum_address("0xdAC17F958D2ee523a2206206994597C13D831ec7"),
    "USDe": Web3.to_checksum_address("0x4c9EDD5852cd905f086C759E8383e09bff1E68B3"),
    "crvUSD": Web3.to_checksum_address("0xf939E0A03FB07F59A73314E73794Be0E57ac1b4E"),
    "FRAX": Web3.to_checksum_address("0x853d955aCEf822Db058eb8505911ED77F175b99e"),
}


@dataclass(frozen=True, slots=True)
class StablecoinMonitorConfig:
    chain_id: int
    rpc_url: str
    db_path: Path
    amount_in: Decimal = Decimal(1)
    threshold: Decimal = Decimal("1.0001")
    slippage_bps: int = 25
    max_slippage_bps: int = 100
    gas_estimate_wei: int = 0
    max_gas_wei: int = 0
    gas_cost_token_raw: int = 0
    flash_loan_fee_bps: int = 5
    min_net_profit_raw: int = 1
    max_pools: int = 6
    max_stale_blocks: int = 2
    mode: str = "fork"
    dry_run: bool = True
    kill_switch_enabled: bool = False
    kill_switch_file: Path | None = None
    allowed_tokens: Mapping[str, str] = field(default_factory=lambda: DEFAULT_STABLECOINS)
    allowed_pools: frozenset[str] = field(default_factory=frozenset)
    blocked_pools: frozenset[str] = field(default_factory=frozenset)

    def flash_loan_fee(self, amount_in: int) -> int:
        return amount_in * self.flash_loan_fee_bps // BASIS_POINT_SCALE

    @property
    def kill_switch_active(self) -> bool:
        return self.kill_switch_enabled or bool(
            self.kill_switch_file and self.kill_switch_file.exists()
        )


@dataclass(frozen=True, slots=True)
class SafetyDecision:
    accepted: bool
    reason: str


@dataclass(frozen=True, slots=True)
class MonitorEvent:
    event: str
    timestamp: str
    mode: str
    dry_run: bool
    route: tuple[dict[str, object], ...]
    amount_in: int
    amount_out: int
    gross_profit: int
    slippage_adjusted_gross_profit: int
    gas_estimate_wei: int
    gas_cost_token_raw: int
    flash_loan_fee_raw: int
    net_profit_raw: int
    accepted: bool
    reason: str
    quote_block: int
    current_block: int
    stale_state: bool

    def to_record(self) -> dict[str, object]:
        return {
            "event": self.event,
            "timestamp": self.timestamp,
            "mode": self.mode,
            "dry_run": self.dry_run,
            "route": list(self.route),
            "amount_in": self.amount_in,
            "amount_out": self.amount_out,
            "gross_profit": self.gross_profit,
            "slippage_adjusted_gross_profit": self.slippage_adjusted_gross_profit,
            "gas_estimate_wei": self.gas_estimate_wei,
            "gas_cost_token_raw": self.gas_cost_token_raw,
            "flash_loan_fee_raw": self.flash_loan_fee_raw,
            "net_profit_raw": self.net_profit_raw,
            "accepted": self.accepted,
            "reason": self.reason,
            "quote_block": self.quote_block,
            "current_block": self.current_block,
            "stale_state": self.stale_state,
        }


class MonitorEventStore:
    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path

    def initialize(self) -> None:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        with sqlite3.connect(self.db_path) as connection:
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS curve_monitor_events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    created_at TEXT NOT NULL,
                    event_type TEXT NOT NULL,
                    mode TEXT NOT NULL,
                    dry_run INTEGER NOT NULL,
                    accepted INTEGER NOT NULL,
                    reason TEXT NOT NULL,
                    net_profit_raw INTEGER NOT NULL,
                    payload_json TEXT NOT NULL
                )
                """
            )
            connection.execute(
                """
                CREATE INDEX IF NOT EXISTS curve_monitor_events_created_at_idx
                ON curve_monitor_events(created_at)
                """
            )

    def save(self, record: Mapping[str, object]) -> int:
        with sqlite3.connect(self.db_path) as connection:
            cursor = connection.execute(
                """
                INSERT INTO curve_monitor_events (
                    created_at,
                    event_type,
                    mode,
                    dry_run,
                    accepted,
                    reason,
                    net_profit_raw,
                    payload_json
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    record["timestamp"],
                    record["event"],
                    record["mode"],
                    int(bool(record["dry_run"])),
                    int(bool(record.get("accepted", False))),
                    str(record.get("reason", "")),
                    sqlite_int64(record.get("net_profit_raw", 0)),
                    json.dumps(record, sort_keys=True),
                ),
            )
            return int(cursor.lastrowid)

    def recent(self, *, limit: int = 20) -> tuple[dict[str, object], ...]:
        with sqlite3.connect(self.db_path) as connection:
            rows = connection.execute(
                """
                SELECT payload_json
                FROM curve_monitor_events
                ORDER BY id DESC
                LIMIT ?
                """,
                (limit,),
            ).fetchall()
        return tuple(json.loads(row[0]) for row in rows)


class TelegramReporter:
    def __init__(self, *, bot_token: str | None, chat_id: str | None) -> None:
        self.bot_token = bot_token
        self.chat_id = chat_id

    @property
    def enabled(self) -> bool:
        return bool(self.bot_token and self.chat_id)

    def send(self, text: str) -> None:
        if not self.enabled:
            return
        assert self.bot_token is not None
        assert self.chat_id is not None
        url = f"https://api.telegram.org/bot{self.bot_token}/sendMessage"
        payload = urllib.parse.urlencode({
            "chat_id": self.chat_id,
            "text": text,
            "disable_web_page_preview": "true",
        }).encode()
        request = urllib.request.Request(url, data=payload, method="POST")
        try:
            with urllib.request.urlopen(request, timeout=10) as response:  # noqa: S310
                response.read()
        except OSError as exc:
            logger.warning(f"Telegram report failed: {type(exc).__name__}: {exc}")


def format_telegram_event(record: Mapping[str, object]) -> str:
    event = str(record.get("event", ""))
    if event == "curve_monitor_started":
        return _format_telegram_lifecycle(record, "started")
    if event == "curve_monitor_stopped":
        return _format_telegram_lifecycle(record, "stopped")
    if event == "curve_fork_simulation":
        return _format_telegram_simulation(record)
    if event == "curve_transaction_attempt":
        return _format_telegram_transaction_attempt(record)
    if event == "curve_monitor_health":
        return _format_telegram_health(record)
    if event.endswith("_error"):
        return _format_telegram_error(record)
    if event == "curve_monitor_candidate":
        return _format_telegram_candidate(record)
    return _format_telegram_generic(record)


def _format_telegram_candidate(record: Mapping[str, object]) -> str:
    label = "accepted" if record.get("accepted") else "rejected"
    return (
        f"[{record['mode']}] {label} Curve candidate\n"
        f"route: {_route_label(record)}\n"
        f"net: {record['net_profit_raw']} raw units\n"
        f"reason: {record['reason']}"
    )


def _format_telegram_lifecycle(record: Mapping[str, object], action: str) -> str:
    return (
        f"[{record.get('mode', 'fork')}] Curve monitor {action}\n"
        f"dry-run: {str(record.get('dry_run', True)).lower()}\n"
        f"reason: {record.get('reason', action)}"
    )


def _format_telegram_simulation(record: Mapping[str, object]) -> str:
    label = "passed" if record.get("accepted") else "failed"
    payload = "supported" if record.get("executor_payload_supported") else "unsupported"
    return (
        f"[{record.get('mode', 'fork')}] fork simulation {label}\n"
        f"route: {_route_label(record)}\n"
        f"net: {record.get('net_profit_raw', 0)} raw units\n"
        f"payload: {payload}\n"
        f"reason: {record.get('reason', 'n/a')}"
    )


def _format_telegram_transaction_attempt(record: Mapping[str, object]) -> str:
    runner_result = record.get("runner_result", {})
    if not isinstance(runner_result, dict):
        runner_result = {}
    tx_hash = runner_result.get("transaction_hash") or record.get("transaction_hash") or "n/a"
    receipt = runner_result.get("receipt_status", record.get("receipt_status", "n/a"))
    return (
        f"[{record.get('mode', 'fork')}] fork transaction attempt\n"
        f"route: {_route_label(record)}\n"
        f"status: {record.get('runner_status', record.get('reason', 'n/a'))}\n"
        f"broadcast: {str(record.get('broadcast', False)).lower()}\n"
        f"receipt: {receipt}\n"
        f"tx: {tx_hash}"
    )


def _format_telegram_error(record: Mapping[str, object]) -> str:
    return (
        f"[{record.get('mode', 'fork')}] Curve monitor error\n"
        f"type: {record.get('error_type', 'error')}\n"
        f"reason: {record.get('reason', 'error')}\n"
        f"detail: {record.get('error', 'n/a')}"
    )


def _format_telegram_health(record: Mapping[str, object]) -> str:
    label = "ok" if record.get("accepted") else "attention"
    return (
        f"[{record.get('mode', 'fork')}] Curve monitor health {label}\n"
        f"reason: {record.get('reason', 'n/a')}\n"
        f"latest age: {record.get('latest_event_age_seconds', 'n/a')}s\n"
        f"errors: {record.get('recent_error_count', 0)}\n"
        f"kill switch: {'active' if record.get('kill_switch_active') else 'inactive'}\n"
        f"telegram: {'enabled' if record.get('telegram_enabled') else 'disabled'}"
    )


def _format_telegram_generic(record: Mapping[str, object]) -> str:
    return (
        f"[{record.get('mode', 'fork')}] {record.get('event', 'curve event')}\n"
        f"accepted: {str(record.get('accepted', False)).lower()}\n"
        f"reason: {record.get('reason', 'n/a')}"
    )


def _route_label(record: Mapping[str, object]) -> str:
    route = record.get("route", [])
    if not isinstance(route, list | tuple):
        return "n/a"
    route_parts = [
        str(hop.get("pool_name") or hop.get("pool_address"))
        for hop in route
        if isinstance(hop, dict)
    ]
    return " -> ".join(route_parts) or "n/a"


def build_monitor_event(
    result: RouteScanResult,
    *,
    config: StablecoinMonitorConfig,
) -> MonitorEvent:
    flash_loan_fee_raw = config.flash_loan_fee(result.amount_in)
    net_profit_raw = (
        result.slippage_adjusted_gross_profit - flash_loan_fee_raw - config.gas_cost_token_raw
    )
    decision = evaluate_safety(result, config=config, net_profit_raw=net_profit_raw)
    return MonitorEvent(
        event="curve_monitor_candidate",
        timestamp=datetime.now(tz=UTC).isoformat(),
        mode=config.mode,
        dry_run=config.dry_run,
        route=tuple(hop.to_record() for hop in result.route),
        amount_in=result.amount_in,
        amount_out=result.amount_out,
        gross_profit=result.gross_profit,
        slippage_adjusted_gross_profit=result.slippage_adjusted_gross_profit,
        gas_estimate_wei=result.gas_estimate_wei,
        gas_cost_token_raw=config.gas_cost_token_raw,
        flash_loan_fee_raw=flash_loan_fee_raw,
        net_profit_raw=net_profit_raw,
        accepted=decision.accepted,
        reason=decision.reason,
        quote_block=result.quote_block,
        current_block=result.current_block,
        stale_state=result.stale_state,
    )


def build_error_record(
    *,
    config: StablecoinMonitorConfig,
    error: Exception,
    context: Mapping[str, object],
) -> dict[str, object]:
    return {
        "event": "curve_monitor_error",
        "timestamp": datetime.now(tz=UTC).isoformat(),
        "mode": config.mode,
        "dry_run": config.dry_run,
        "accepted": False,
        "reason": "error",
        "error_type": type(error).__name__,
        "error": str(error),
        "context": dict(context),
        "net_profit_raw": 0,
    }


def evaluate_safety(
    result: RouteScanResult,
    *,
    config: StablecoinMonitorConfig,
    net_profit_raw: int,
) -> SafetyDecision:
    if config.kill_switch_active:
        return SafetyDecision(accepted=False, reason="kill_switch_enabled")
    if not config.dry_run:
        return SafetyDecision(accepted=False, reason="real_execution_disabled")
    if result.stale_state:
        return SafetyDecision(accepted=False, reason="stale_state")
    if result.slippage_bps > config.max_slippage_bps:
        return SafetyDecision(accepted=False, reason="slippage_above_limit")
    if config.max_gas_wei > 0 and result.gas_estimate_wei > config.max_gas_wei:
        return SafetyDecision(accepted=False, reason="gas_above_limit")
    if not _route_uses_allowed_tokens(result, allowed_tokens=set(config.allowed_tokens.values())):
        return SafetyDecision(accepted=False, reason="token_not_allowed")
    if _route_uses_blocked_pools(result, blocked_pools=config.blocked_pools):
        return SafetyDecision(accepted=False, reason="pool_blocked")
    if config.allowed_pools and not _route_uses_allowed_pools(
        result,
        allowed_pools=config.allowed_pools,
    ):
        return SafetyDecision(accepted=False, reason="pool_not_allowed")
    if net_profit_raw < config.min_net_profit_raw:
        return SafetyDecision(accepted=False, reason="net_profit_below_minimum")
    return SafetyDecision(accepted=True, reason="net_profit_above_minimum")


def run_monitor_iteration(
    config: StablecoinMonitorConfig,
    *,
    store: MonitorEventStore,
    reporter: TelegramReporter,
) -> tuple[dict[str, object], ...]:
    if config.kill_switch_active:
        record = {
            "event": "curve_monitor_stopped",
            "timestamp": datetime.now(tz=UTC).isoformat(),
            "mode": config.mode,
            "dry_run": config.dry_run,
            "accepted": False,
            "reason": "kill_switch_enabled",
            "net_profit_raw": 0,
            "kill_switch_file": str(config.kill_switch_file or ""),
        }
        store.save(record)
        return (record,)

    w3 = configure_web3(rpc_url=config.rpc_url, chain_id=config.chain_id)
    discovery = CurveMetaRegistryDiscovery.from_web3(w3=w3, chain_id=config.chain_id)
    quoter = OnChainCurveRouteQuoter(w3=w3)
    current_block = w3.eth.block_number
    token_manager = Erc20TokenManager(chain_id=config.chain_id)

    records: list[dict[str, object]] = []
    for start_symbol, start_token_address in config.allowed_tokens.items():
        try:
            start_token = token_manager.get_erc20token(start_token_address, silent=True)
            amount_in = parse_token_quantity(config.amount_in, start_token.decimals)
        except Exception as exc:  # noqa: BLE001 - unsupported token should not stop monitor
            records.append(
                build_error_record(
                    config=config,
                    error=exc,
                    context={"start": start_symbol},
                )
            )
            continue
        for via_symbol, via_token_address in config.allowed_tokens.items():
            if via_symbol == start_symbol:
                continue
            try:
                records.extend(
                    _scan_pair(
                        config,
                        discovery=discovery,
                        quoter=quoter,
                        start_token_address=start_token.address,
                        via_token_address=Web3.to_checksum_address(via_token_address),
                        amount_in=amount_in,
                        current_block=current_block,
                    )
                )
            except Exception as exc:  # noqa: BLE001 - monitor records pair failure and continues
                records.append(
                    build_error_record(
                        config=config,
                        error=exc,
                        context={"start": start_symbol, "via": via_symbol},
                    )
                )

    if not records:
        records.append({
            "event": "curve_monitor_no_candidates",
            "timestamp": datetime.now(tz=UTC).isoformat(),
            "mode": config.mode,
            "dry_run": config.dry_run,
            "accepted": False,
            "reason": "no_candidates",
            "net_profit_raw": 0,
        })

    for record in records:
        store.save(record)
        if record.get("accepted"):
            reporter.send(format_telegram_event(record))
    return tuple(records)


def _scan_pair(
    config: StablecoinMonitorConfig,
    *,
    discovery: CurveMetaRegistryDiscovery,
    quoter: OnChainCurveRouteQuoter,
    start_token_address: str,
    via_token_address: str,
    amount_in: int,
    current_block: int,
) -> tuple[dict[str, object], ...]:
    pools = discovery.find_pools_for_pair(start_token_address, via_token_address)
    metadata = [
        discovery.get_pool_metadata(pool, token_in=start_token_address, token_out=via_token_address)
        for pool in pools[: config.max_pools]
    ]
    graph = build_token_graph(metadata)
    routes = find_two_hop_cycles(
        graph,
        start_token=start_token_address,
        via_token=via_token_address,
    )
    scanner_config = CurveRouteScannerConfig(
        amount_in=amount_in,
        threshold=config.threshold,
        gas_estimate_wei=config.gas_estimate_wei,
        slippage_bps=config.slippage_bps,
        quote_block=current_block,
        current_block=current_block,
        max_stale_blocks=config.max_stale_blocks,
    )

    records: list[dict[str, object]] = []
    for route in routes:
        try:
            result = evaluate_route(route, quoter=quoter, config=scanner_config)
            records.append(build_monitor_event(result, config=config).to_record())
        except Exception as exc:  # noqa: BLE001 - keep scanning other routes
            records.append(
                build_error_record(
                    config=config,
                    error=exc,
                    context={
                        "start_token": start_token_address,
                        "via_token": via_token_address,
                        "route": [hop.to_record() for hop in route],
                    },
                )
            )
    return tuple(records)


def _route_uses_allowed_tokens(
    result: RouteScanResult,
    *,
    allowed_tokens: set[str],
) -> bool:
    return all(
        hop.token_in in allowed_tokens and hop.token_out in allowed_tokens for hop in result.route
    )


def _route_uses_allowed_pools(
    result: RouteScanResult,
    *,
    allowed_pools: Iterable[str],
) -> bool:
    allowed_pool_set = set(allowed_pools)
    return all(hop.pool_address in allowed_pool_set for hop in result.route)


def _route_uses_blocked_pools(
    result: RouteScanResult,
    *,
    blocked_pools: Iterable[str],
) -> bool:
    blocked_pool_set = {Web3.to_checksum_address(pool) for pool in blocked_pools}
    return any(
        Web3.to_checksum_address(hop.pool_address) in blocked_pool_set for hop in result.route
    )


def sqlite_int64(value: object) -> int:
    parsed = int(value)
    return max(SQLITE_INT64_MIN, min(SQLITE_INT64_MAX, parsed))

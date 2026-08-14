import importlib.util
from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace

import pytest


def _load_curve_stable_monitor():
    script_path = Path(__file__).resolve().parents[2] / "scripts" / "curve_stable_monitor.py"
    spec = importlib.util.spec_from_file_location("curve_stable_monitor_script", script_path)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


curve_stable_monitor = _load_curve_stable_monitor()


@dataclass(frozen=True, slots=True)
class FakeFlashLoanProvider:
    value: str


class FakeRunnerModule:
    DEFAULT_ARTIFACT_PATH = Path("/default/executor.json")
    DEFAULT_POOL_ARTIFACT_PATH = Path("/default/pool.json")
    FlashLoanProvider = FakeFlashLoanProvider

    def __init__(self) -> None:
        self.calls: list[dict[str, object]] = []

    def run_transaction_runner(self, **kwargs) -> dict[str, object]:
        self.calls.append(kwargs)
        return {
            "event": "curve_transaction_attempt",
            "accepted": False,
            "reason": "fail_closed_at_profit_check",
        }


def test_runner_flags_default_to_preflight_only():
    args = curve_stable_monitor.build_arg_parser().parse_args([
        "--rpc-url",
        "http://127.0.0.1:8545",
    ])

    assert args.run_passed_simulations is False
    assert args.runner_broadcast_to_fork is False
    assert args.runner_flash_loan_provider == "fork-pool"
    assert args.kill_switch_file is None
    assert args.tokens is None
    assert args.curve_api_tokens == "off"


def test_build_config_uses_kill_switch_file(tmp_path):
    args = curve_stable_monitor.build_arg_parser().parse_args([
        "--rpc-url",
        "http://127.0.0.1:8545",
        "--kill-switch-file",
        str(tmp_path / "curve-monitor.kill"),
    ])

    config = curve_stable_monitor.build_config(args)

    assert config.kill_switch_file == tmp_path / "curve-monitor.kill"


def test_build_config_uses_blocked_pools():
    args = curve_stable_monitor.build_arg_parser().parse_args([
        "--rpc-url",
        "http://127.0.0.1:8545",
        "--blocked-pools",
        "0x2222222222222222222222222222222222222222",
    ])

    config = curve_stable_monitor.build_config(args)

    assert config.blocked_pools == frozenset({
        "0x2222222222222222222222222222222222222222",
    })


def test_build_config_uses_manual_token_override():
    args = curve_stable_monitor.build_arg_parser().parse_args([
        "--rpc-url",
        "http://127.0.0.1:8545",
        "--tokens",
        "DAI,WBTC",
        "--token",
        "WBTC=0x2260FAC5E5542a773Aa44fBCfeDf7C193bc2C599",
    ])

    config = curve_stable_monitor.build_config(args)

    assert config.allowed_tokens["WBTC"] == "0x2260FAC5E5542a773Aa44fBCfeDf7C193bc2C599"


def test_build_config_rejects_unknown_token_after_token_map_is_built():
    args = curve_stable_monitor.build_arg_parser().parse_args([
        "--rpc-url",
        "http://127.0.0.1:8545",
        "--tokens",
        "DAI,NOT_A_TOKEN",
    ])

    with pytest.raises(ValueError, match="NOT_A_TOKEN"):
        curve_stable_monitor.build_config(args)


def test_run_transaction_runner_for_simulation_passes_exact_event_id(tmp_path):
    fake_runner = FakeRunnerModule()
    args = SimpleNamespace(
        runner_artifact_path=None,
        runner_pool_artifact_path=None,
        runner_flash_loan_provider="fork-pool",
        runner_aave_pool_addresses_provider="0x2f39d218133AFaB8F2B819B1066c7E434Ad94E9e",
        runner_broadcast_to_fork=False,
        runner_max_retries=2,
        runner_retry_delay=0.25,
        runner_max_gas_price_wei=100,
    )
    config = SimpleNamespace(
        rpc_url="http://127.0.0.1:8545",
        db_path=tmp_path / "curve-monitor.db",
    )

    record = curve_stable_monitor.run_transaction_runner_for_simulation(
        args=args,
        config=config,
        simulation_event_id=42,
        runner_module=fake_runner,
    )

    assert record["event"] == "curve_transaction_attempt"
    assert fake_runner.calls == [
        {
            "rpc_url": "http://127.0.0.1:8545",
            "db_path": tmp_path / "curve-monitor.db",
            "artifact_path": Path("/default/executor.json"),
            "pool_artifact_path": Path("/default/pool.json"),
            "flash_loan_provider": fake_runner.FlashLoanProvider("fork-pool"),
            "aave_pool_addresses_provider": "0x2f39d218133AFaB8F2B819B1066c7E434Ad94E9e",
            "event_id": 42,
            "broadcast": False,
            "max_retries": 2,
            "retry_delay": 0.25,
            "max_gas_price_wei": 100,
        }
    ]

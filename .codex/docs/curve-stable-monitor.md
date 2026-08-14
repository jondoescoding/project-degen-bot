# Curve Stablecoin Monitor

First safe monitor slice for the Curve stablecoin arbitrage goal.

## Current Scope

- Dry-run only.
- Intended RPC target: local Anvil mainnet fork at `http://127.0.0.1:8545`.
- Scans configured stablecoin pairs through the Curve MetaRegistry discovery layer.
- Evaluates two-hop Curve cycles.
- Persists every candidate/error event to SQLite.
- Emits structured JSON logs.
- Can send concise Telegram reports when `TELEGRAM_BOT_TOKEN` and `TELEGRAM_CHAT_ID` are set.
- Can replay emitted candidates against the current fork block with `--simulate-candidates`.
- Fork simulation records include generated executor swap calls under `executor_swap_calls`.
- Long-running service loops use `Erc20TokenManager.get_erc20token(...)` so repeated iterations reuse registered token helpers instead of recreating them.

## Run On VPS

```bash
systemctl status anvil-mainnet-fork.service
cd /opt/project-degen-bot
ETH_RPC_URL=http://127.0.0.1:8545 \
  uv run python scripts/curve_stable_monitor.py \
  --iterations 1 \
  --max-pools 3 \
  --threshold 1.0001 \
  --simulate-candidates
```

Expanded one-off scans can load token symbols directly from Curve's public pool API:

```bash
uv run python scripts/curve_token_universe.py --profile stable --format env
uv run python scripts/curve_token_universe.py --profile all --format env
```

Use `--curve-api-tokens stable` for dollar-stable assets discovered from Curve pools. Use
`--curve-api-tokens all` to include ERC-20 BTC, LST, and other Curve coins too. Native ETH is
skipped because the current scanner expects ERC-20 token metadata.

```bash
ETH_RPC_URL=http://127.0.0.1:8545 \
  uv run python scripts/curve_stable_monitor.py \
  --iterations 1 \
  --curve-api-tokens all \
  --amount-in 1000 \
  --max-pools 8 \
  --threshold 1.0000 \
  --simulate-candidates \
  --db-path /tmp/curve-all-assets.db
```

Default database:

```text
/root/.config/degenbot/curve_monitor.db
```

## Stop

The monitor command is foreground by default. Stop it with `Ctrl+C`.

The safer production-style pause is the file kill switch. When the file exists, the monitor records
`curve_monitor_stopped` with `reason=kill_switch_enabled` and skips scanning.

```bash
touch /root/.config/degenbot/curve_monitor.kill
systemctl restart curve-stable-monitor.service
```

Resume dry-run monitoring:

```bash
rm -f /root/.config/degenbot/curve_monitor.kill
systemctl restart curve-stable-monitor.service
```

The VPS services are:

```bash
systemctl status anvil-mainnet-fork.service
systemctl status curve-stable-monitor.service
systemctl status curve-monitor-frontend.service
```

Stop them with:

```bash
systemctl stop curve-stable-monitor.service
systemctl stop curve-monitor-frontend.service
systemctl stop anvil-mainnet-fork.service
```

Dashboard access is local-only on the VPS:

```bash
ssh -L 8091:127.0.0.1:8091 degencode-vps
```

Then open `http://127.0.0.1:8091`.

## Telegram Setup

The bot token alone is not enough. Telegram delivery also needs a `TELEGRAM_CHAT_ID`.

1. Send any message to the bot from the Telegram account or group that should receive alerts.
2. Run:

```bash
cd /opt/project-degen-bot
TELEGRAM_BOT_TOKEN="$TELEGRAM_BOT_TOKEN" \
  /root/.local/bin/uv run python scripts/curve_telegram_setup.py
```

3. Put the printed `chat_id` into `/etc/default/curve-stable-monitor` as
   `TELEGRAM_CHAT_ID=...`.
4. Restart the dry-run monitor:

```bash
systemctl restart curve-stable-monitor.service
```

Optional one-message delivery check:

```bash
TELEGRAM_BOT_TOKEN="$TELEGRAM_BOT_TOKEN" \
  /root/.local/bin/uv run python scripts/curve_telegram_setup.py --send-test
```

The test message is labeled `[fork]`.

Monitor Telegram messages are event-specific:

- monitor started/stopped
- candidate accepted/rejected
- fork simulation passed/failed with payload support status
- fork transaction attempt with broadcast, receipt, and tx hash fields
- monitor errors with error type and detail

## Safety Defaults

- `dry_run=True`
- `mode=fork`
- no private key handling
- no transaction signing
- no real mainnet execution path
- kill switch available through `--kill-switch`
- live service kill switch file: `/root/.config/degenbot/curve_monitor.kill`
- max slippage, max gas, allowed token, allowed pool, flash-loan fee, and minimum net profit gates are configured before a candidate can be accepted
- known unsupported executor pools can be blocked with `--blocked-pools`; blocked candidates use
  `reason=pool_blocked`, and fork simulation records use `reason=source_pool_blocked` instead of
  trying to build executor calldata
- the installed systemd monitor scans `DAI,USDC` only while the public fork RPC is in use

## Still Missing

- More pool-family adapters for executor payloads. Current executable payload support is
  conservative:
  - supported: plain Curve `exchange`
  - supported: Curve `exchange_underlying`, including first-hop `exchange_underlying` when the
    pool is not explicitly blocked
  - blocked on the installed monitor: Aave Curve pool `0xDeBF20617708857ebe4F679508E7b7863a8A8EeE`
  - unsupported if not blocked: Aave pool routes
- Real Telegram delivery requires a chat ID in `TELEGRAM_CHAT_ID`. Use
  `scripts/curve_telegram_setup.py` after sending the bot one message.
- Real mainnet mode remains intentionally absent.

## Health Check

```text
scripts/curve_monitor_health.py
src/degenbot/curve/health.py
```

The health check reads the SQLite event feed, checks recent event freshness, counts recent error
events, checks systemd service state, and records a `curve_monitor_health` event.

```bash
cd /opt/project-degen-bot
/root/.local/bin/uv run python scripts/curve_monitor_health.py \
  --db-path /root/.config/degenbot/curve_monitor.db \
  --kill-switch-file /root/.config/degenbot/curve_monitor.kill \
  --max-event-age-seconds 180
```

Exit codes:

- `0`: monitor is healthy enough to keep watching.
- `2`: stale feed, recent errors, no events, inactive service, or active kill switch.

Missing `TELEGRAM_CHAT_ID` is treated as a warning in the health reason
(`ok;telegram_disabled`) rather than a hard monitor failure. Add `--send-telegram` after the chat
ID is configured to send the health summary.

An active kill-switch file is treated as attention, not OK. The health record includes
`kill_switch_active=true` and the kill-switch file path.

For recurring checks, use `--send-telegram-on-attention` instead of `--send-telegram` so Telegram
only receives health messages when the monitor needs attention.

## Fork Executor Smoke

Use a fresh fork or a real archive RPC. The long-running publicnode fork can reject historical
account lookups after its fork block ages.

The smoke deploys a fork-only `ForkFlashLoanPool`, deploys `CurveStableArbExecutor` against that
pool, funds the pool, and calls `executeFlashLoan`. It does not use a private key and does not add
mainnet execution. Passing `--broadcast` sends a real transaction to the local fork after preflight;
broadcast is guarded to localhost RPC URLs only.

It can also use live Aave V3 on the fork:

```bash
/root/.local/bin/uv run python scripts/curve_executor_fork_smoke.py --rpc-url http://127.0.0.1:8555 --db-path /tmp/curve-smoke.db --flash-loan-provider aave-v3 --broadcast
```

```bash
rm -f /tmp/curve-smoke.db
/root/.foundry/bin/anvil --host 127.0.0.1 --port 8555 --fork-url https://ethereum.publicnode.com --auto-impersonate
cd /opt/project-degen-bot
/root/.local/bin/uv run python scripts/curve_stable_monitor.py --rpc-url http://127.0.0.1:8555 --db-path /tmp/curve-smoke.db --iterations 1 --tokens DAI,USDC --max-pools 3 --simulate-candidates
/root/.local/bin/uv run python scripts/curve_executor_fork_smoke.py --rpc-url http://127.0.0.1:8555 --db-path /tmp/curve-smoke.db --event-id <simulation-event-id>
/root/.local/bin/uv run python scripts/curve_executor_fork_smoke.py --rpc-url http://127.0.0.1:8555 --db-path /tmp/curve-smoke.db --broadcast
```

Good fork-smoke outcomes:

- `fail_closed_at_profit_check`: swaps executed and the executor rejected the unprofitable cycle.
- `execution_passed`: swaps executed and final balance satisfied the configured minimum profit.

Bad / needs-adapter outcome:

- `reverted_before_profit_check` with `SwapFailed`.

## Fork Transaction Runner

```text
scripts/curve_transaction_runner.py
src/degenbot/curve/transaction_runner.py
```

This is stricter than the smoke script. It only loads `curve_fork_simulation` records that already:

- are `mode=fork`
- are `dry_run=true`
- have `accepted=true`
- have `reason=simulation_passed`
- have `executor_payload_supported=true`
- include generated `executor_swap_calls`

It refuses remote RPC URLs and only allows localhost fork RPCs. It also records the caller nonce
before/after the run, the observed gas price, max gas price setting, retry count, and the fork
executor result back into SQLite as a `curve_transaction_attempt` event.

The frontend Runs view includes `curve_transaction_attempt` entries and shows source simulation
ID, runner status, broadcast flag, receipt status, transaction hash, and `real execution disabled`.
The frontend summary and Settings view also show latest health, Telegram status, and kill-switch
state so the default screen makes operator status obvious.

Preflight only:

```bash
cd /opt/project-degen-bot
/root/.local/bin/uv run python scripts/curve_transaction_runner.py \
  --rpc-url http://127.0.0.1:8555 \
  --db-path /tmp/curve-smoke.db \
  --event-id <passed-simulation-event-id>
```

Broadcast to the local fork only:

```bash
/root/.local/bin/uv run python scripts/curve_transaction_runner.py \
  --rpc-url http://127.0.0.1:8555 \
  --db-path /tmp/curve-smoke.db \
  --event-id <passed-simulation-event-id> \
  --broadcast-to-fork \
  --max-gas-price-wei 100000000000 \
  --max-retries 1
```

The runner intentionally has no real mainnet mode.

The monitor can optionally hand accepted fork simulations to the runner:

```bash
/root/.local/bin/uv run python scripts/curve_stable_monitor.py \
  --rpc-url http://127.0.0.1:8555 \
  --db-path /tmp/curve-smoke.db \
  --iterations 1 \
  --simulate-candidates \
  --run-passed-simulations
```

This is preflight-only by default. Add `--runner-broadcast-to-fork` only when you explicitly want
the runner to send a transaction to the localhost fork. The installed systemd monitor does not use
`--run-passed-simulations` yet.

Latest verified fresh-fork smoke result:

```text
status=fail_closed_at_profit_check
route=3pool -> busd
entrypoint=executeFlashLoan
pool=ForkFlashLoanPool
```

Latest verified broadcast result:

```text
status=broadcast_reverted_fail_closed
receipt_status=0
preflight_reason=ProfitBelowMinimum
route=3pool -> busd
```

Latest verified Aave V3 fork broadcast:

```text
flash_loan_provider=aave-v3
pool=0x87870Bca3F3fD6335C3F4ce8392D69350B4fA4E2
status=broadcast_reverted_fail_closed
receipt_status=0
```

Latest verified underlying-first fork broadcast:

```text
status=broadcast_reverted_fail_closed
receipt_status=0
preflight_reason=ProfitBelowMinimum
route=busd:exchange_underlying -> 3pool:exchange
tx=0x91c7f50bbb514516428c7d209045e00f7127078d83a09c994cf78b0a44c00944
```

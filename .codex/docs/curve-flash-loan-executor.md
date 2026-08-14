# Curve Flash-Loan Executor

First executor contract slice for the Curve stablecoin arbitrage goal.

## Current Choice

The first implementation uses an Aave V3-style `flashLoanSimple` receiver.

Why Aave first:

- The repo already has Aave protocol references and docs.
- The callback shape is simple enough to test locally.
- Premium handling is explicit: the callback receives `premium` and must leave `amount + premium` for repayment.

Balancer remains a reasonable alternative later, especially if we want multi-asset loans or cheaper routing. It should be compared again before any real deployment.

## Contract

```text
tests/curve/contracts/src/CurveStableArbExecutor.sol
```

Safety behavior:

- Owner-only flash-loan launch.
- Kill switch through `setKilled`.
- Allowed token list.
- Allowed swap target list.
- Max trade size.
- Max gas price.
- Deadline per execution payload.
- Profit token must match flash-loan asset.
- Optional per-swap approval fields for real Curve calls:
  - `approvalToken`
  - `approvalSpender`
  - `approvalAmount`
- Swap approvals are allowed-token and allowed-target gated.
- Swap approvals are reset after each successful call.
- Reverts unless final balance covers `principal + premium + minNetProfit`.
- Sends only post-repayment profit to `profitRecipient`.
- Approves only the exact repayment amount after all checks pass.

## Tests

```bash
cd /opt/project-degen-bot/tests/curve/contracts
/root/.foundry/bin/forge test -vv
```

Verified cases:

- Profitable flash loan sends profit and repays pool.
- Reverts below minimum profit.
- Reverts when killed.
- Reverts when token is not allowed.
- Reverts when trade size is too large.
- Reverts when target is not allowed.
- Reverts when execution payload is expired.
- Profitable approval-based swap approves the target, repays the pool, sends profit, and resets allowance.
- Reverts when approval token is not allowed.
- Reverts when approval spender is not allowed.

## Python Payload Builder

```text
src/degenbot/curve/execution_payload.py
```

The fork simulation now also builds dry-run executor swap calls from monitored Curve route
quotes. Each hop is translated into the target pool address plus calldata for:

- `exchange(int128,int128,uint256,uint256)`
- `exchange_underlying(int128,int128,uint256,uint256)`

The builder sets `min_dy` from the quoted output after the configured slippage buffer. This is
still not a transaction sender. It only proves that a candidate can be shaped into the exact call
array expected by `CurveStableArbExecutor`.

Each generated swap call now includes approval fields matching the executor struct, so real Curve
pools can pull the input token with `transferFrom` during `exchange` or `exchange_underlying`.

Verified with:

```bash
cd /opt/project-degen-bot
/root/.local/bin/uv run ruff check src/degenbot/curve/execution_payload.py src/degenbot/curve/simulation.py tests/curve/test_execution_payload.py tests/curve/test_curve_simulation.py
/root/.local/bin/uv run pytest tests/curve/test_execution_payload.py tests/curve/test_curve_simulation.py tests/curve/test_curve_monitor.py tests/curve/test_route_scanner.py tests/curve/test_curve_quote_watcher.py tests/curve/test_discovery.py tests/curve/test_stableswap_ng.py -q
cd /opt/project-degen-bot/tests/curve/contracts
/root/.foundry/bin/forge test -q
```

## Fork Smoke

```text
scripts/curve_executor_fork_smoke.py
tests/curve/contracts/src/ForkFlashLoanPool.sol
```

This deploys a fork-only flash-loan pool and the executor to a local fork, funds the pool from an
impersonated stablecoin holder, allows the generated tokens/targets, and calls
`executeFlashLoan` with monitor-generated Curve calldata.

It can also use live Aave V3 on the fork:

```bash
/root/.local/bin/uv run python scripts/curve_executor_fork_smoke.py \
  --rpc-url http://127.0.0.1:8555 \
  --db-path /tmp/curve-smoke.db \
  --flash-loan-provider aave-v3 \
  --broadcast
```

The Aave path resolves the Pool address from Ethereum mainnet's Aave V3
`PoolAddressesProvider`, then deploys the executor against that pool. Broadcast remains
localhost-only.

The smoke path is:

```text
owner -> executor.executeFlashLoan
executor -> fork pool.flashLoanSimple
fork pool -> executor.executeOperation
executor -> Curve pools
executor -> fork pool repayment approval
fork pool -> transferFrom repayment
```

Default mode uses `eth_call`. Passing `--broadcast` sends a real transaction to the local fork
after the preflight call. Broadcast mode is guarded to localhost RPC URLs only.

Observed on a fresh temporary Anvil fork:

- Supported plain-first routes reach `ProfitBelowMinimum`.
- That means the fork flash-loan pool lent funds, real Curve calls executed through the executor,
  and then the executor failed closed because the cycle was not profitable.
- Broadcast mode returns `broadcast_reverted_fail_closed` with a tx hash and `receipt_status=0`
  for an unprofitable route that preflights as `ProfitBelowMinimum`.
- Aave V3 fork broadcast has been verified with:
  - provider: `aave-v3`
  - pool: `0x87870Bca3F3fD6335C3F4ce8392D69350B4fA4E2`
  - status: `broadcast_reverted_fail_closed`
  - receipt status: `0`
- Supported executor route calls now include:
  - plain Curve `exchange`
  - Curve `exchange_underlying`, including as the first hop when the pool is not explicitly
    blocked by the unsupported-adapter list
- A fresh fork verified `busd:exchange_underlying -> 3pool:exchange` reaches
  `ProfitBelowMinimum`, proving the route calldata executed and failed closed at the profit gate.
- Broadcast mode for that same underlying-first route returned `broadcast_reverted_fail_closed`,
  `receipt_status=0`, and tx hash
  `0x91c7f50bbb514516428c7d209045e00f7127078d83a09c994cf78b0a44c00944`.
- Aave Curve pool routes are still marked `executor_payload_unsupported` instead of producing
  executor calldata. Fresh-fork probe results:
  - `3pool:exchange -> aave:exchange_underlying` reached `SwapFailed`, not
    `ProfitBelowMinimum`.
  - Direct EOA call to Aave pool `exchange_underlying(0,1,...)` after DAI funding and approval
    reverted with empty reason.
  - Keep this pool blocked until a dedicated adapter or pool-exclusion decision is implemented.

The long-running `anvil-mainnet-fork.service` currently uses `https://ethereum.publicnode.com`.
After the fork block ages, publicnode rejects some historical account lookups as archive requests.
For this smoke, use a fresh temporary fork or a real archive RPC.

## Still Unsafe / Missing

- Not deployed anywhere.
- Fork-only transaction broadcast exists in `scripts/curve_executor_fork_smoke.py --broadcast`.
- Fork smoke can use `ForkFlashLoanPool` or live Aave V3 on a local fork.
- Not all discovered pool families are executable. Current payload support is conservative and
  still excludes Aave Curve pool routes after fork-probed `SwapFailed` behavior.
- No private key support by design.
- No real mainnet execution path.
- No audit.

Before deployment, add more pool-specific calldata adapters, then require the fork smoke to reach
`ProfitBelowMinimum` or `execution_passed` for every executable candidate class.

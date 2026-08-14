# Curve Quote Watcher

Dry-run watcher for repeatedly quoting a configured Curve two-token path and printing
structured threshold status. This is the first CURVE-SETUP watcher pass; it is not a
trading bot.

Protocol source of truth:

- Local navigation note: `.codex/docs/curve-finance-source-of-truth.md`
- Official Curve integration docs: https://docs.curve.finance/developer/integration/stableswap-ng/

The watcher does not use private keys, approvals, transactions, flash loans, or Telegram.
It only reads from an RPC endpoint and prints JSON records to stdout.

## Default 3pool Smoke

```bash
export ETH_RPC_URL="https://eth-mainnet.g.alchemy.com/v2/<alchemy-api-key>"
uv run python scripts/curve_quote_watcher.py --iterations 1
```

Defaults:

- Chain: Ethereum mainnet (`--chain-id 1`)
- Pool: Curve.fi DAI/USDC/USDT 3pool (`0xbEbc44782C7dB0a1A60Cb6fe97d0b483032FF1C7`)
- Token in: DAI (`0x6B175474E89094C44Da98b954EedeAC495271d0F`)
- Token out: USDC (`0xA0b86991c6218b36c1d19D4a2e9Eb0cE3606eB48`)
- Coin path: `0 -> 1`
- Amount in: `1` DAI
- Threshold: `1.01` output-token units per input-token unit
- Quote source: `degenbot` (`CurveStableswapPool.calculate_tokens_out_from_tokens_in`)

## Useful Overrides

```bash
uv run python scripts/curve_quote_watcher.py \
  --threshold 1.0002 \
  --interval 5 \
  --iterations 12 \
  --quote-source degenbot

# Curve Route Scanner

This repo now has a first dry-run Curve route scanner for Ethereum mainnet. It builds a token/pool graph from the Curve MetaRegistry discovery layer, searches two-hop cycles for a configured token pair, quotes each hop on-chain, and emits one structured JSON record per candidate.

Protocol source:

- Local navigation note: `.codex/docs/curve-finance-source-of-truth.md`
- Official AddressProvider docs: https://docs.curve.finance/developer/integration/address-provider/
- Official MetaRegistry docs: https://docs.curve.finance/developer/integration/meta-registry/
- Official Stableswap-NG integration docs: https://docs.curve.finance/developer/integration/stableswap-ng/

Example:

```bash
export ETH_RPC_URL="https://eth-mainnet.g.alchemy.com/v2/<api-key>"
uv run python scripts/curve_route_scanner.py \
  --chain-id 1 \
  --start-token 0x6B175474E89094C44Da98b954EedeAC495271d0F \
  --via-token 0xA0b86991c6218b36c1d19D4a2e9Eb0cE3606eB48 \
  --amount-in 1 \
  --threshold 1.01 \
  --slippage-bps 25 \
  --gas-estimate-wei 0 \
  --max-pools 3
```

Implemented scope:

- Dry-run only: no keys, approvals, transactions, flash loans, or execution paths.
- Uses the MetaRegistry discovery layer to find pools for the configured token pair.
- Builds a `networkx.MultiDiGraph` with direct coin edges and underlying coin edges when underlying coins differ from direct pool coins.
- Finds two-hop cycles using different pools for outbound and return legs.
- Quotes each hop through `OnChainStableswapNgQuoter`, delegating pricing math to Curve pool contracts.
- Emits candidate records with raw gross profit, profit ratio, threshold status, configured gas estimate, slippage-adjusted output/profit/threshold status, quote block, current block, and stale-state status.

Live smoke evidence on 2026-06-21:

- Command shape: `ETH_RPC_URL=<alchemy-mainnet-url> uv run python scripts/curve_route_scanner.py --max-pools 3 --threshold 1.01 --slippage-bps 25 --gas-estimate-wei 0`.
- The DAI/USDC discovery seed found 19 candidate pools through the MetaRegistry.
- The first 3 pools produced 6 two-hop route candidates at block `25369383`.
- Candidate pools included 3pool, aave, and busd routes.
- All emitted candidates were below the default `1.01` threshold and below the slippage-adjusted threshold.

Still out of scope:

- Cross-DEX routes.
- Automatic pool universe ranking beyond the configured `--max-pools` discovery slice.
- Gas conversion into token-denominated net profit.
- Transaction or executor paths.
# Stableswap-NG Quote Support

This repo's first Stableswap-NG quote layer is deliberately dry-run and on-chain.
It delegates quote math to deployed Curve contracts instead of implementing local NG
invariant math before fork-test coverage exists.

Protocol source:

- Local navigation note: `.codex/docs/curve-finance-source-of-truth.md`
- Official Stableswap-NG integration docs: https://docs.curve.finance/developer/integration/stableswap-ng/

Implemented scope:

- `OnChainStableswapNgQuoter.quote_exact_input()` calls pool `get_dy`.
- `OnChainStableswapNgQuoter.quote_exact_output()` calls pool `get_dx`.
- `underlying=True` routes to `get_dy_underlying` and `get_dx_underlying` for metapools.
- `dynamic_fee()` reads pair-specific dynamic fees when exposed by the pool.
- The direct-Web3 quote path in `scripts/curve_quote_watcher.py` now uses this shared quoter.

Why on-chain first:

- Stableswap-NG dynamic fees are state-dependent.
- Oracle-rate, rebasing, and ERC-4626 assets need pool-specific rate handling.
- Local math should come later with fork tests comparing against on-chain `get_dy` and `get_dx`.

Unsupported in this first pass:

- Local Python invariant math for Stableswap-NG.
- Route discovery and pair selection; that belongs to `degen-ldu.3`.
- Profit ranking, gas/slippage modeling, and path graph search; that belongs to `degen-ldu.9`.
- Any transaction, approval, flash-loan, or private-key flow.

Live smoke evidence on 2026-06-21:

- Ethereum mainnet Stableswap-NG factory: `0x6A8cbed756804B16E05E741eDaBd5cB544AE21bf`.
- Factory pool index `5`: `0x76Ae7A7DC125E4163a2137e650b7726231FdB917`.
- At block `25369274`, `get_dy(0, 1, 1000000000000)` returned `108054077901298619`.
- At block `25369274`, `get_dx(0, 1, 1000000000000)` returned `3`.

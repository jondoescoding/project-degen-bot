# Curve MetaRegistry Discovery

This repo now has a first dry-run discovery layer for Curve pools on Ethereum.

Protocol source:

- Local navigation note: `.codex/docs/curve-finance-source-of-truth.md`
- Official AddressProvider docs: https://docs.curve.finance/developer/integration/address-provider/
- Official MetaRegistry docs: https://docs.curve.finance/developer/integration/meta-registry/

Implemented scope:

- Ethereum Curve AddressProvider constant: `0x0000000022D53366457F9d5E68Ec105046FC4383`.
- MetaRegistry resolution through AddressProvider ID `7`.
- Pair pool lookup through `find_pools_for_coins`.
- Pool metadata normalization for coins, underlying coins, decimals, balances, underlying balances, LP token, pool asset type, meta-pool flag, registry handlers, and pair coin indices.

Live smoke evidence on 2026-06-21:

- MetaRegistry resolved to `0xF98B45FA17DE75FB1aD0e7aFD971b0ca00e379fC`.
- DAI/USDC discovery returned 19 pools at block `25369305`.
- First pool was Curve 3pool `0xbEbc44782C7dB0a1A60Cb6fe97d0b483032FF1C7`.
- 3pool metadata included DAI, USDC, and USDT, decimals `(18, 6, 6)`, LP token `0x6c3F90f043a72FA612cbac8115EE7e52BDe6E490`, and pair coin indices `(0, 1, False)`.

Still out of scope:

- Ranking pools or routes.
- Gas/slippage/profit modeling.
- NetworkX route graph search.
- Transaction or executor paths.

Those belong to `degen-ldu.9` after this discovery layer is available.

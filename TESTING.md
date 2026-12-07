# Testing — on-chain verification (StudioNet, 2026-12-07)

Contract: `0x155bb4CEd4F067fc104ee71B82c314612cC6D704`
Deploy tx: `0x6646e15016b03951c80427f562032e7c5c2cde88ac7d735628af66aeb5e54f09` (FINALIZED)
Constructor: tolerance 500 bps, challenge window 172800 s (48 h).
Deployer/submitter: `0x14EfCb4206fd242495935B3ebE40A41DEfb33cf6`.

All writes below were sent through genlayer-js with the full
`genlayer estimate-fees --json` preset and polled to FINALIZED, then read
back through `get_check` / `get_check_challenges` / `list_checks` — the
values here are the on-chain reads, not expectations.

## Seeded checks (all PENDING, challenge windows open)

| # | Asset | Polyester | Kraken ref | Deviation | Verdict | attest tx |
|---|-------|-----------|------------|-----------|---------|-----------|
| 0 | BTC/USDT | $47,838.40 | $47,837.20 | 0 bps | INSIDE_BAND | `0xf5b5315bcabef4cdf1695abd1e66bdbf855cf5215c0990d01b36d7e888e7730c` |
| 1 | ETH/USDT | $1,487.42 | $1,486.47 | 6 bps | INSIDE_BAND | `0xb140469aa2e229d9f0c19a89b7c34585747d01fb9d2f3984f21510fe84c94a4e` |
| 2 | SOL/USDT | $61.69 | $61.65 | 6 bps | INSIDE_BAND | `0xe84dcc15e6ebeab4f16d56bd0eda42bf8373fd8d29de10f63b5d15d57519f74a` |

Sanity: the recorded Polyester prices match what Polyester's public
markets page showed at build time, and the Kraken references match
Kraken's public ticker at the same moment (independently curl-verified
before seeding). The ETH and SOL deviations are non-zero, which exercises
the deterministic bps computation end-to-end; BTC's $1.20 gap rounds to
0 bps under integer arithmetic.

## Challenge path (exercised live)

Check #2 (SOL) was challenged with the counter-source
`https://www.binance.com/en/price/solana`
(tx `0x845bee7660789db8f04522e5dc66ba58d81ae37dc145b13772d21728a87e2679`,
FINALIZED). The consensus ruling was **FAILED** — the counter page did not
yield a price that would flip the verdict (the rendered content carried
no usable counter-evidence), so the check stands, and the challenge is
logged on-chain: `get_check_challenges(2)` returns 1 entry with result
FAILED, and check #2 now has `challenge_count = 1`, still PENDING.

## Finalize path

`finalize_check` is time-gated by the 48 h challenge window, so it cannot
be exercised until the windows close (check #0 deadline: unix 1796802324,
2026-12-09). The finalize transition itself is purely deterministic
(status + deadline check only, no consensus round), and the same code
path pattern is live in our earlier deployed contracts.

## What a reviewer can do right now

- Read the three seeded checks in the app:
  https://adryanryan03-create.github.io/priceguard-studio/
- Read them on-chain: `get_check_count()` → 3, `list_checks(0, 10)`,
  `get_check(0|1|2)`, `get_check_challenges(2)`.
- Run a fresh check on another supported asset (LTC, AVAX, BCH) via
  `attest_price`, or challenge any PENDING check with a third public
  price page via `challenge_check`.

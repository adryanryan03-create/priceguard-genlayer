# PriceGuard — Cross-Venue Price Deviation Attestation for Polyester

PriceGuard is a GenLayer **Intelligent Contract** (StudioNet) that attests
whether a **Polyester** testnet DEX spot price tracks an independent market
reference — and by exactly how much. Each check stores Polyester's price, a
Kraken reference price, and the deviation between them in basis points,
computed **deterministically on-chain** in integer arithmetic. Standing
checks can be disputed by anyone for 48 hours and then finalized.

## Live deployment

- **Contract:** `0x155bb4CEd4F067fc104ee71B82c314612cC6D704` (GenLayer StudioNet)
- **Explorer:** https://explorer-studio.genlayer.com/address/0x155bb4CEd4F067fc104ee71B82c314612cC6D704
- **Deploy tx:** `0x6646e15016b03951c80427f562032e7c5c2cde88ac7d735628af66aeb5e54f09` (FINALIZED)
- **App (PriceGuard Studio):** https://adryanryan03-create.github.io/priceguard-studio/
- **Constructor:** tolerance 500 bps (5% band), challenge window 172800 s (48 h)

## Why it exists

Polyester is a testnet DEX whose spot prices come from its own feed.
Nothing on-chain attests whether a Polyester market price actually tracks
the wider market, or how far it drifts. PriceGuard turns "Polyester's BTC
price looks about right" into a consensus-verified, publicly disputable
record — the two prices, the exact deviation, and a challenge log.

## The mechanism — three layers, only the first is an LLM

1. **Consensus extraction.** The leader renders Polyester's public
   spot-markets page (`https://testnet.polyester.com/markets/spot`) and an
   independent public reference ticker (Kraken's public API) and an LLM
   reads the last price for the pair off each. Every validator re-renders
   both sources and re-reads the prices; the extraction is accepted under
   the **comparative equivalence principle** only when both sides agree on
   which prices were found, the prices match within 1% (the pages update
   live, so cent-exact agreement is impossible), and they imply the same
   band verdict.
2. **Deterministic numeric core.** The contract — not the LLM — converts
   the agreed price strings to integer USD cents and computes
   `deviation_bps = |poly − ref| × 10000 / ref` in pure integer
   arithmetic. The verdict is a band test: deviation ≤ tolerance
   (default 500 bps) is `INSIDE_BAND`; anything above is
   `DEVIATION_FLAGGED`. An LLM cannot talk its way into a verdict: the
   numbers decide.
3. **Optimistic lifecycle.** Every successful check opens a 48-hour
   challenge window. Anyone may dispute it with a counter-source (a third
   public price page): a second consensus round weighs the recorded
   prices against the counter-source, and an upheld challenge flips the
   record to `OVERTURNED`; a failed challenge is appended to a public
   challenge log and the check stands. After the deadline anyone can
   finalize — finalization is purely deterministic (state + transaction
   time). A check whose price cannot be extracted from a source is stored
   honestly as `EXTRACTION_FAILED` with the failing side named
   (`POLYESTER` / `REFERENCE` / `BOTH`) — never as a fabricated price.

## How this differs from our earlier contracts

FactAnchor snapshots page facts; CrossCheck corroborates a textual claim
across two pages; QuoteVerify/QuoteAttest match a quotation verbatim
inside an excerpt; DropCheck reads airdrop terms; EventVerify resolves
event outcomes. PriceGuard's subject is a **number from a live market**,
its proof is a **deterministic deviation computation** over two
independently extracted prices, and its verdict is a **numeric band
test** — no text matching, no claim corroboration, no excerpt proof.

## Contract API

Writes:

- `attest_price(asset)` — run a check for one asset
  (`BTC`, `ETH`, `SOL`, `LTC`, `AVAX`, `BCH` — the Polyester spot markets
  that also have a public Kraken USD ticker).
- `challenge_check(check_id, counter_url)` — dispute a `PENDING` check
  with a third public price page.
- `finalize_check(check_id)` — finalize a `PENDING` check after its
  challenge deadline.

Views:

- `get_check(check_id)`, `get_status(check_id)`, `get_check_count()`
- `list_checks(offset, limit)` — paginated summaries
- `get_challenge_count()`, `get_challenge(index)`,
  `get_check_challenges(check_id)`
- `get_tolerance_bps()`, `get_challenge_window_seconds()`

## Files

- `price_guard.py` — the Intelligent Contract (deployed byte-identical).
- `TESTING.md` — what was seeded and verified on-chain, with tx hashes.

The companion app, **PriceGuard Studio**, lives in
https://github.com/adryanryan03-create/priceguard-studio and reads this
contract live from the browser (genlayer-js, no backend, no caching).

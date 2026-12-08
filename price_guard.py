# { "Depends": "py-genlayer:1jb45aa8ynh2a9c9xn3b7qqh8sm5q93hwfp7jqmwsfhh8jpz09h6" }

import json
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from genlayer import *


@allow_storage
@dataclass
class PriceCheck:
    submitter: str
    asset: str               # e.g. "BTC"
    pair: str                # e.g. "BTC/USDT" (Polyester market)
    polyester_url: str
    reference_url: str
    polyester_price_cents: u256   # last price on Polyester, USD cents; 0 if not extracted
    reference_price_cents: u256   # last price on the reference venue, USD cents; 0 if not extracted
    deviation_bps: u256      # |poly - ref| * 10000 / ref, deterministic; 0 if not computed
    verdict: str             # INSIDE_BAND / DEVIATION_FLAGGED / EXTRACTION_FAILED
    status: str              # PENDING / FINALIZED / OVERTURNED / REJECTED
    failure_side: str        # NONE / POLYESTER / REFERENCE / BOTH
    challenge_count: u256
    proposed_at: u256        # unix seconds (transaction time)
    challenge_deadline: u256  # unix seconds; 0 when no window was opened
    finalized_at: u256       # unix seconds; 0 until FINALIZED


@allow_storage
@dataclass
class Challenge:
    check_id: str
    challenger: str
    counter_url: str
    result: str              # UPHELD / FAILED
    finding: str             # one-sentence summary of the round-2 verdict


class PriceGuard(gl.Contract):
    """
    PriceGuard — cross-venue price deviation attestation for the
    Polyester testnet DEX, with a deterministic on-chain numeric
    core and an optimistic challenge lifecycle.

    WHY THIS EXISTS. Polyester is a testnet DEX whose spot prices
    are served by its own feed. Nothing on-chain attests whether
    a Polyester market price actually tracks the wider market, or
    how far it drifts. PriceGuard turns "Polyester's BTC price
    looks about right" into a consensus-verified, disputable
    on-chain record: the Polyester price, an independent reference
    price, and the exact deviation between them in basis points.

    THE MECHANISM — three layers, only the first is an LLM:

      1. CONSENSUS EXTRACTION. The leader renders Polyester's
         public spot-markets page and an independent public
         reference ticker (Kraken's public API) and an LLM reads
         the last price for the pair off each. Every validator
         re-renders both sources and re-reads the prices; the
         extraction is accepted under the comparative equivalence
         principle only when both sides agree on which prices
         were found, the prices match within 1% (the pages
         update live, so cent-exact agreement is impossible), and
         both readings imply the same verdict against the
         contract's configured deviation band — the very band
         the deterministic core below tests against, so two
         readings on opposite sides of the band are never
         equivalent.
      2. DETERMINISTIC NUMERIC CORE. The contract — not the LLM —
         converts the agreed price strings to integer USD cents
         and computes deviation_bps = |poly - ref| * 10000 / ref
         in pure integer arithmetic. The verdict is a band test:
         deviation <= tolerance (default 500 bps) is INSIDE_BAND,
         anything above is DEVIATION_FLAGGED. An LLM cannot talk
         its way into a verdict: the numbers decide.
      3. OPTIMISTIC LIFECYCLE. Every successful check opens a
         48-hour challenge window. Anyone may dispute it with a
         counter-source (a third public price page): a second
         consensus round weighs the recorded prices against the
         counter-source, and an upheld challenge flips the record
         to OVERTURNED. After the deadline anyone can finalize —
         finalization is purely deterministic (state + tx time).
         A check whose price cannot be extracted from a source is
         stored honestly as EXTRACTION_FAILED with the failing
         side named — never as a fabricated price.

    HOW THIS DIFFERS FROM OUR EARLIER CONTRACTS. FactAnchor
    snapshots page facts; CrossCheck corroborates a textual claim
    across two pages; QuoteVerify/QuoteAttest match a quotation
    verbatim inside an excerpt; DropCheck reads airdrop terms;
    EventVerify resolves event outcomes. PriceGuard's subject is
    a NUMBER from a live market, its proof is a deterministic
    deviation computation over two independently extracted
    prices, and its verdict is a numeric band test — no text
    matching, no claim corroboration, no excerpt proof.

    Supported assets are the Polyester spot markets that also
    have a public Kraken USD ticker: BTC, ETH, SOL, LTC, AVAX,
    BCH (all priced at or above ~$1, so cent precision is
    meaningful).
    """

    checks: TreeMap[str, PriceCheck]
    check_ids: DynArray[str]
    check_count: u256
    challenges: TreeMap[str, Challenge]
    challenge_count_total: u256
    challenge_index_lists: TreeMap[str, str]
    tolerance_bps: u256
    challenge_window_seconds: u256

    DEFAULT_TOLERANCE_BPS = 500        # 5% band
    DEFAULT_WINDOW_SECONDS = 172800    # 48 hours
    POLYESTER_MARKETS_URL = "https://testnet.polyester.com/markets/spot"
    KRAKEN_API = "https://api.kraken.com/0/public/Ticker?pair="

    # Asset -> (Polyester pair label, Kraken pair code). Kept as a
    # method (not a class-level dict) so the GenVM only ever sees
    # plain strings.
    def _asset_info(self, asset: str):
        if asset == "BTC":
            return ("BTC/USDT", "XBTUSD")
        if asset == "ETH":
            return ("ETH/USDT", "ETHUSD")
        if asset == "SOL":
            return ("SOL/USDT", "SOLUSD")
        if asset == "LTC":
            return ("LTC/USDT", "LTCUSD")
        if asset == "AVAX":
            return ("AVAX/USDT", "AVAXUSD")
        if asset == "BCH":
            return ("BCH/USDT", "BCHUSD")
        return None

    def __init__(self, tolerance_bps: int = 0, challenge_window_seconds: int = 0):
        tol = int(tolerance_bps)
        if tol <= 0:
            tol = self.DEFAULT_TOLERANCE_BPS
        if tol > 5000:
            tol = 5000
        self.tolerance_bps = u256(tol)
        window = int(challenge_window_seconds)
        if window <= 0:
            window = self.DEFAULT_WINDOW_SECONDS
        if window < 60:
            window = 60
        if window > 30 * 24 * 3600:
            window = 30 * 24 * 3600
        self.challenge_window_seconds = u256(window)
        self.challenge_count_total = u256(0)
        self.check_count = u256(0)

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    def _now(self) -> int:
        # Deterministic transaction time. GenVM pins the clock to
        # the transaction timestamp, so the leader and every
        # validator see the same value.
        try:
            raw = gl.message_raw.get("datetime")
            if raw:
                dt = datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
                if dt.tzinfo is None:
                    dt = dt.replace(tzinfo=timezone.utc)
                return int(dt.timestamp())
        except Exception:
            pass
        return int(time.time())

    def _validate_url(self, url: str) -> str:
        cleaned = url.strip()
        if not (cleaned.startswith("https://") or cleaned.startswith("http://")):
            raise Exception("URL must start with http:// or https://")
        if len(cleaned) > 512:
            raise Exception("URL must be at most 512 characters")
        return cleaned

    def _parse_cents(self, text: str) -> int:
        # Deterministic decimal-string -> integer cents parser.
        # Keeps digits and the first dot only; truncates past 2
        # decimals. Returns 0 for anything unparseable.
        t = str(text).replace(",", "").replace("$", "").strip()
        kept = ""
        dot_seen = False
        for ch in t:
            if ch in "0123456789":
                kept += ch
            elif ch == "." and not dot_seen:
                kept += ch
                dot_seen = True
        if not kept or kept == ".":
            return 0
        if "." in kept:
            whole, frac = kept.split(".", 1)
        else:
            whole, frac = kept, ""
        if not whole:
            whole = "0"
        frac = (frac + "00")[:2]
        try:
            return int(whole) * 100 + int(frac)
        except Exception:
            return 0

    def _extract_prices(self, asset: str, pair_label: str, kraken_pair: str) -> dict:
        # One consensus round over BOTH sources. The leader renders
        # Polyester's markets page and the Kraken ticker and reads
        # both last prices; validators repeat both renders and
        # accept the leader's reading only under the comparative
        # principle below (live pages move, so the agreement is on
        # found-flags, ~1% price proximity, and the same implied
        # band verdict — not on identical cents).
        polyester_url = self.POLYESTER_MARKETS_URL
        reference_url = self.KRAKEN_API + kraken_pair

        def run_extraction() -> str:
            poly_text = str(gl.nondet.web.render(polyester_url, mode="text"))[:9000]
            ref_text = str(gl.nondet.web.render(reference_url, mode="text"))[:2500]
            task = f"""
Read two live price sources and report the last traded price of
one asset on each. Use ONLY the source content below; never guess
and never rely on prior knowledge of prices.

SOURCE 1 — the Polyester DEX public spot markets page. Find the
row for the pair {pair_label} (it may be written "{pair_label}"
or with a dash instead of the slash). Report its LAST PRICE in
USD (the main price column for that row, not the 24h high, low,
open, or index price).

SOURCE 2 — a Kraken public API ticker response (JSON). Inside
"result", the entry for the pair holds "c": [last trade price,
lot volume]. Report that first "c" value as the last price in
USD.

Source 1 content:
{poly_text}

Source 2 content:
{ref_text}

Respond in JSON:
{{
    "found_polyester": str // exactly "YES" if the {pair_label}
                 // row and its last price appear in Source 1,
                 // otherwise exactly "NO".
    "polyester_price": str // the last price from Source 1 as a
                 // plain decimal number (no commas, no currency
                 // symbol), or exactly "0" if not found.
    "found_reference": str // exactly "YES" if the ticker JSON in
                 // Source 2 contains a "c" last-trade price,
                 // otherwise exactly "NO".
    "reference_price": str // the last price from Source 2 as a
                 // plain decimal number, or exactly "0" if not
                 // found.
}}
It is mandatory that you respond only using the JSON format above,
nothing else. Your output must be only JSON without any formatting
prefix or suffix, perfectly parsable by a JSON parser.
            """
            result = gl.nondet.exec_prompt(task).replace("```json", "").replace("```", "")
            parsed = json.loads(result)
            return json.dumps(parsed, sort_keys=True)

        tol_bps = int(self.tolerance_bps)
        extracted = json.loads(
            gl.eq_principle.prompt_comparative(
                run_extraction,
                principle=(
                    "Both outputs are JSON price readings of the "
                    "same two live sources taken moments apart. "
                    "They are equivalent if: found_polyester is "
                    "identical in both, found_reference is "
                    "identical in both, and — for each source found "
                    "— the two reported prices agree within 1% "
                    "relative difference (the pages update live, "
                    "so exact equality is not expected), and the "
                    "price pair implies the same verdict against "
                    f"this contract's configured deviation band "
                    f"of {tol_bps} bps — the same band the "
                    "contract's deterministic verdict uses. If "
                    f"one reading's implied deviation is at or "
                    f"below {tol_bps} bps and the other's is "
                    "above it, the two readings are NOT "
                    "equivalent, even if the prices agree within "
                    "1%. Small numeric differences from live price "
                    "movement are acceptable; a different "
                    "found/not-found outcome or a price "
                    "disagreement above 1% is not."
                ),
            )
        )
        fp = str(extracted.get("found_polyester", "NO")).strip().upper()
        fr = str(extracted.get("found_reference", "NO")).strip().upper()
        return {
            "found_polyester": fp == "YES",
            "found_reference": fr == "YES",
            "polyester_price": str(extracted.get("polyester_price", "0")),
            "reference_price": str(extracted.get("reference_price", "0")),
        }

    def _adjudicate_challenge(
        self,
        check: PriceCheck,
        counter_url: str,
    ) -> dict:
        # Round 2: consensus weighs the recorded check against a
        # challenger's counter-source (a third public price page).
        # The challenge is UPHELD only if the counter-source
        # credibly shows the recorded REFERENCE price was wrong by
        # enough to flip the band verdict — e.g. the counter-source
        # shows a reference price on the other side of the band
        # from the recorded one. A counter-source that roughly
        # agrees with the recorded reference price, or that shows
        # only Polyester's own price, does NOT overturn the check.
        def run_ruling() -> str:
            def render_capped(url: str) -> str:
                return str(gl.nondet.web.render(url, mode="text"))[:3500]

            counter = render_capped(counter_url)
            recorded_poly = int(check.polyester_price_cents)
            recorded_ref = int(check.reference_price_cents)
            task = f"""
You are adjudicating a DISPUTE over a recorded price check. Use
ONLY the counter-source content below plus the recorded values;
never guess and never rely on prior knowledge of prices.

Recorded check (asset {check.asset}, pair {check.pair}):
- Polyester price recorded: {recorded_poly} USD cents
- Reference (Kraken) price recorded: {recorded_ref} USD cents
- Recorded deviation: {int(check.deviation_bps)} bps
- Recorded verdict: {check.verdict} (band: {int(self.tolerance_bps)} bps)

Counter-source cited by the challenger:
{counter}

The challenge is UPHELD only if the counter-source credibly
shows a market price for {check.asset} that, used as the
reference against the recorded Polyester price, would FLIP the
recorded verdict (deviation on the other side of the
{int(self.tolerance_bps)} bps band). A counter-source that
roughly agrees with the recorded reference price, that shows no
clear price for {check.asset}, or that merely repeats
Polyester's own price does NOT overturn the check.

Respond in JSON:
{{
    "challenge_upheld": str // exactly one of: "yes" (the counter-
                  // source overturns the check) or "no" (the
                  // check stands).
    "finding": str // ONE short sentence (max 200 chars)
                  // explaining the ruling.
}}
It is mandatory that you respond only using the JSON format above,
nothing else. Your output must be only JSON without any formatting
prefix or suffix, perfectly parsable by a JSON parser.
            """
            result = gl.nondet.exec_prompt(task).replace("```json", "").replace("```", "")
            return json.dumps(json.loads(result), sort_keys=True)

        ruling = json.loads(
            gl.eq_principle.prompt_comparative(
                run_ruling,
                principle=(
                    "Both outputs are JSON rulings on the same "
                    "challenge. They are equivalent if "
                    "challenge_upheld is exactly the same and the "
                    "findings give the same reason in substance. "
                    "Wording, punctuation and level of detail may "
                    "differ."
                ),
            )
        )
        upheld = str(ruling.get("challenge_upheld", "no")).strip().lower()
        finding = str(ruling.get("finding", "")).strip() or "The counter-source does not overturn the check."
        return {"upheld": upheld == "yes", "finding": finding[:240]}

    # ------------------------------------------------------------------
    # Public write methods — the state machine
    # ------------------------------------------------------------------

    @gl.public.write
    def attest_price(self, asset: str) -> None:
        clean_asset = asset.strip().upper()
        info = self._asset_info(clean_asset)
        if info is None:
            raise Exception("Unsupported asset; use one of: BTC, ETH, SOL, LTC, AVAX, BCH")
        pair_label, kraken_pair = info
        polyester_url = self.POLYESTER_MARKETS_URL
        reference_url = self.KRAKEN_API + kraken_pair

        ext = self._extract_prices(clean_asset, pair_label, kraken_pair)
        poly_cents = self._parse_cents(ext["polyester_price"]) if ext["found_polyester"] else 0
        ref_cents = self._parse_cents(ext["reference_price"]) if ext["found_reference"] else 0
        if ext["found_polyester"] and poly_cents <= 0:
            ext["found_polyester"] = False
        if ext["found_reference"] and ref_cents <= 0:
            ext["found_reference"] = False

        if ext["found_polyester"] and ext["found_reference"]:
            # Deterministic numeric core: integer deviation in bps.
            diff = poly_cents - ref_cents
            if diff < 0:
                diff = -diff
            deviation_bps = (diff * 10000) // ref_cents
            if deviation_bps <= int(self.tolerance_bps):
                verdict = "INSIDE_BAND"
            else:
                verdict = "DEVIATION_FLAGGED"
            status = "PENDING"
            failure_side = "NONE"
        else:
            deviation_bps = 0
            verdict = "EXTRACTION_FAILED"
            status = "REJECTED"
            if not ext["found_polyester"] and not ext["found_reference"]:
                failure_side = "BOTH"
            elif not ext["found_polyester"]:
                failure_side = "POLYESTER"
            else:
                failure_side = "REFERENCE"

        now = self._now()
        deadline = now + int(self.challenge_window_seconds) if status == "PENDING" else 0

        check_id = str(int(self.check_count))
        self.check_count = u256(int(self.check_count) + 1)
        self.checks[check_id] = PriceCheck(
            submitter=str(gl.message.sender_address),
            asset=clean_asset,
            pair=pair_label,
            polyester_url=polyester_url,
            reference_url=reference_url,
            polyester_price_cents=u256(poly_cents),
            reference_price_cents=u256(ref_cents),
            deviation_bps=u256(deviation_bps),
            verdict=verdict,
            status=status,
            failure_side=failure_side,
            challenge_count=u256(0),
            proposed_at=u256(now),
            challenge_deadline=u256(deadline),
            finalized_at=u256(0),
        )
        self.check_ids.append(check_id)

    @gl.public.write
    def challenge_check(self, check_id: str, counter_url: str) -> None:
        clean_id = check_id.strip()
        if clean_id not in self.checks:
            raise Exception("Price check not found")
        check = self.checks[clean_id]
        if check.status != "PENDING":
            raise Exception("Only a PENDING check can be challenged")
        now = self._now()
        if now > int(check.challenge_deadline):
            raise Exception("The challenge window has closed")
        clean_counter = self._validate_url(counter_url)
        if clean_counter in (check.polyester_url, check.reference_url):
            raise Exception("The counter-source must differ from both recorded sources")

        ruling = self._adjudicate_challenge(check, clean_counter)

        index = str(int(self.challenge_count_total))
        result = "UPHELD" if ruling["upheld"] else "FAILED"
        self.challenges[index] = Challenge(
            check_id=clean_id,
            challenger=str(gl.message.sender_address),
            counter_url=clean_counter,
            result=result,
            finding=ruling["finding"],
        )
        self.challenge_count_total = u256(int(self.challenge_count_total) + 1)
        if clean_id in self.challenge_index_lists and self.challenge_index_lists[clean_id]:
            self.challenge_index_lists[clean_id] = (
                self.challenge_index_lists[clean_id] + "," + index
            )
        else:
            self.challenge_index_lists[clean_id] = index

        check.challenge_count = u256(int(check.challenge_count) + 1)
        if ruling["upheld"]:
            check.status = "OVERTURNED"
        self.checks[clean_id] = check

    @gl.public.write
    def finalize_check(self, check_id: str) -> None:
        clean_id = check_id.strip()
        if clean_id not in self.checks:
            raise Exception("Price check not found")
        check = self.checks[clean_id]
        if check.status != "PENDING":
            raise Exception("Only a PENDING check can be finalized")
        now = self._now()
        if now < int(check.challenge_deadline):
            raise Exception("The challenge window is still open")
        check.status = "FINALIZED"
        check.finalized_at = u256(now)
        self.checks[clean_id] = check

    # ------------------------------------------------------------------
    # Public view methods
    # ------------------------------------------------------------------

    def _check_dict(self, check_id: str, c: PriceCheck) -> dict:
        return {
            "check_id": check_id,
            "submitter": c.submitter,
            "asset": c.asset,
            "pair": c.pair,
            "polyester_url": c.polyester_url,
            "reference_url": c.reference_url,
            "polyester_price_cents": int(c.polyester_price_cents),
            "reference_price_cents": int(c.reference_price_cents),
            "deviation_bps": int(c.deviation_bps),
            "verdict": c.verdict,
            "status": c.status,
            "failure_side": c.failure_side,
            "challenge_count": int(c.challenge_count),
            "proposed_at": int(c.proposed_at),
            "challenge_deadline": int(c.challenge_deadline),
            "finalized_at": int(c.finalized_at),
        }

    @gl.public.view
    def get_check(self, check_id: str) -> dict:
        if check_id not in self.checks:
            raise Exception("Price check not found")
        return self._check_dict(check_id, self.checks[check_id])

    @gl.public.view
    def get_status(self, check_id: str) -> dict:
        if check_id not in self.checks:
            raise Exception("Price check not found")
        c = self.checks[check_id]
        return {
            "check_id": check_id,
            "asset": c.asset,
            "verdict": c.verdict,
            "status": c.status,
            "deviation_bps": int(c.deviation_bps),
            "challenge_count": int(c.challenge_count),
            "challenge_deadline": int(c.challenge_deadline),
        }

    @gl.public.view
    def get_check_count(self) -> int:
        return int(self.check_count)

    @gl.public.view
    def list_checks(self, offset: str, limit: str) -> dict:
        # Paginated summaries over every check, oldest first.
        try:
            off = int(offset)
            lim = int(limit)
        except Exception:
            raise Exception("offset and limit must be integers")
        if off < 0:
            raise Exception("offset must be >= 0")
        if lim < 1:
            lim = 1
        if lim > 100:
            lim = 100
        total = int(self.check_count)
        entries = []
        for i in range(off, min(off + lim, total)):
            check_id = self.check_ids[i]
            c = self.checks[check_id]
            entries.append(
                {
                    "check_id": check_id,
                    "asset": c.asset,
                    "pair": c.pair,
                    "polyester_price_cents": int(c.polyester_price_cents),
                    "reference_price_cents": int(c.reference_price_cents),
                    "deviation_bps": int(c.deviation_bps),
                    "verdict": c.verdict,
                    "status": c.status,
                    "failure_side": c.failure_side,
                    "challenge_count": int(c.challenge_count),
                    "challenge_deadline": int(c.challenge_deadline),
                }
            )
        return {
            "total": total,
            "offset": off,
            "limit": lim,
            "returned": len(entries),
            "entries": entries,
        }

    @gl.public.view
    def get_challenge_count(self) -> int:
        return int(self.challenge_count_total)

    @gl.public.view
    def get_challenge(self, index: str) -> dict:
        if index not in self.challenges:
            raise Exception("Challenge not found")
        c = self.challenges[index]
        return {
            "index": int(index),
            "check_id": c.check_id,
            "challenger": c.challenger,
            "counter_url": c.counter_url,
            "result": c.result,
            "finding": c.finding,
        }

    @gl.public.view
    def get_check_challenges(self, check_id: str) -> dict:
        # Every challenge ever filed against one check, oldest
        # first, read from the check's own index list.
        if check_id in self.challenge_index_lists and self.challenge_index_lists[check_id]:
            indices = self.challenge_index_lists[check_id].split(",")
        else:
            indices = []
        entries = []
        for idx in indices:
            c = self.challenges[idx]
            entries.append(
                {
                    "index": int(idx),
                    "challenger": c.challenger,
                    "counter_url": c.counter_url,
                    "result": c.result,
                    "finding": c.finding,
                }
            )
        return {"check_id": check_id, "total": len(entries), "entries": entries}

    @gl.public.view
    def get_tolerance_bps(self) -> int:
        return int(self.tolerance_bps)

    @gl.public.view
    def get_challenge_window_seconds(self) -> int:
        return int(self.challenge_window_seconds)

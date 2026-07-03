"""
data/nse_fetcher.py — NSE Option Chain Data Fetcher.

Fetches option chain from NSE India every `refresh_interval` seconds.
Falls back to realistic mock data when:
  - use_mock_data = True (demo/testing)
  - NSE is unreachable (network block, holiday, outside market hours)

NSE Option Chain API endpoint:
  https://www.nseindia.com/api/option-chain-indices?symbol=NIFTY

The API requires:
  - Browser-like headers (User-Agent, Referer, Accept)
  - A fresh session cookie (obtained by first visiting the main page)

Raw response schema (simplified):
  data.records.data[]:
    {
      "strikePrice": 22000,
      "expiryDate": "29-May-2025",
      "CE": {"openInterest": 12345, "changeinOpenInterest": 678, ...},
      "PE": {"openInterest": 9876, "changeinOpenInterest": 543, ...}
    }
"""
from __future__ import annotations
import datetime
import math
import random
import time
from typing import Optional

import requests

from core.config import Config
from utils.logger import get_logger

logger = get_logger(__name__)

NSE_BASE = "https://www.nseindia.com"
NSE_OC_URL = "https://www.nseindia.com/api/option-chain-indices?symbol={symbol}"
NSE_PRIME_URLS = [
    "https://www.nseindia.com",
    "https://www.nseindia.com/option-chain",
    "https://www.nseindia.com/market-data/live-equity-market",
]
NSE_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/124.0.0.0 Safari/537.36"
    ),
    "Accept": "*/*",
    "Accept-Language": "en-US,en;q=0.9,hi;q=0.8",
    "Accept-Encoding": "gzip, deflate, br",
    "Referer": "https://www.nseindia.com/option-chain",
    "X-Requested-With": "XMLHttpRequest",
    "sec-ch-ua": '"Chromium";v="124", "Google Chrome";v="124"',
    "sec-ch-ua-mobile": "?0",
    "sec-ch-ua-platform": '"Windows"',
    "sec-fetch-dest": "empty",
    "sec-fetch-mode": "cors",
    "sec-fetch-site": "same-origin",
    "Connection": "keep-alive",
}


class NSEOptionChainFetcher:
    """
    Fetches and normalises the NSE option chain into a per-strike dict.

    Output format (per strike):
        {
            22000: {
                "strike": 22000,
                "put_oi": 1234567,
                "call_oi": 987654,
                "put_coi": 45678,    # change in OI (positive = buildup)
                "call_coi": 23456,
                "put_ltp": 120.5,
                "call_ltp": 95.3,
                "put_vol": 10000,
                "call_vol": 8000,
                "put_iv": 12.3,
                "call_iv": 11.8,
            },
            ...
        }
    """

    def __init__(self, config: Config) -> None:
        self.config = config
        self._session: Optional[requests.Session] = None
        self._last_fetch: float = 0.0
        self._prev_snapshot: dict = {}
        self._mock_state = MockMarketState(config)

    # ── Public API ────────────────────────────────────────────────────────

    def fetch(self) -> tuple[dict, float]:
        """
        Returns (option_chain_dict, spot_price).
        option_chain_dict is keyed by strike (int).
        """
        if self.config.use_mock_data:
            return self._fetch_mock()

        try:
            raw = self._fetch_nse_raw()
            chain, spot = self._parse_raw(raw)
            self._prev_snapshot = chain
            return chain, spot
        except Exception as exc:
            logger.warning("NSE fetch failed (%s); falling back to mock.", exc)
            return self._fetch_mock()

    def get_spot_price(self) -> float:
        _, spot = self.fetch()
        return spot

    # ── NSE real fetch ────────────────────────────────────────────────────

    def _get_session(self) -> requests.Session:
        if self._session is None:
            import time as _time
            s = requests.Session()
            s.headers.update(NSE_HEADERS)
            # NSE requires visiting multiple pages to get valid cookies
            for url in NSE_PRIME_URLS:
                try:
                    s.get(url, timeout=self.config.nse_timeout)
                    _time.sleep(0.5)
                except Exception:
                    pass
            self._session = s
        return self._session

    def reset_session(self) -> None:
        """Force a new session — call this if you get 401/403/404."""
        self._session = None

    def _fetch_nse_raw(self) -> dict:
        import time as _time
        url = NSE_OC_URL.format(symbol=self.config.symbol)
        s = self._get_session()
        resp = s.get(url, timeout=self.config.nse_timeout)
        # On auth/session errors, reset cookies and retry once
        if resp.status_code in (401, 403, 404):
            logger.warning("NSE returned %d — resetting session and retrying", resp.status_code)
            self.reset_session()
            s = self._get_session()
            _time.sleep(1)
            resp = s.get(url, timeout=self.config.nse_timeout)
        resp.raise_for_status()
        return resp.json()

    def _parse_raw(self, raw: dict) -> tuple[dict, float]:
        """Parse the raw NSE JSON into our normalised dict format."""
        records = raw.get("records", {})
        data = records.get("data", [])
        spot = float(records.get("underlyingValue", 0))

        # Grab nearest expiry
        expiry_dates = records.get("expiryDates", [])
        nearest_expiry = expiry_dates[0] if expiry_dates else None

        chain: dict = {}
        for row in data:
            if nearest_expiry and row.get("expiryDate") != nearest_expiry:
                continue
            strike = int(row.get("strikePrice", 0))
            ce = row.get("CE") or {}
            pe = row.get("PE") or {}

            chain[strike] = {
                "strike": strike,
                "put_oi": float(pe.get("openInterest", 0) or 0),
                "call_oi": float(ce.get("openInterest", 0) or 0),
                "put_coi": float(pe.get("changeinOpenInterest", 0) or 0),
                "call_coi": float(ce.get("changeinOpenInterest", 0) or 0),
                "put_ltp": float(pe.get("lastPrice", 0) or 0),
                "call_ltp": float(ce.get("lastPrice", 0) or 0),
                "put_vol": float(pe.get("totalTradedVolume", 0) or 0),
                "call_vol": float(ce.get("totalTradedVolume", 0) or 0),
                "put_iv": float(pe.get("impliedVolatility", 0) or 0),
                "call_iv": float(ce.get("impliedVolatility", 0) or 0),
            }

        return chain, spot

    # ── Mock fetch ────────────────────────────────────────────────────────

    def _fetch_mock(self) -> tuple[dict, float]:
        return self._mock_state.generate_snapshot()


# ── Realistic mock data generator ────────────────────────────────────────

class MockMarketState:
    """
    Generates realistic intraday option chain snapshots for demo/testing.
    Simulates:
      - Trending / ranging spot price
      - OI buildup consistent with a bullish or bearish institutional scenario
      - VWAP touch and rejection events
    """

    SYMBOL_SPOTS = {
        "NIFTY": 24200.0,
        "BANKNIFTY": 52500.0,
        "FINNIFTY": 23800.0,
    }
    SYMBOL_GAPS = {"NIFTY": 50, "BANKNIFTY": 100, "FINNIFTY": 50}

    def __init__(self, config: Config) -> None:
        self.config = config
        self.symbol = config.symbol
        self.gap = self.SYMBOL_GAPS.get(self.symbol, 50)

        self._spot = self.SYMBOL_SPOTS.get(self.symbol, 24200.0)
        self._tick = 0
        self._session_bias = random.choice(["BULLISH", "BEARISH", "NEUTRAL"])
        self._base_atm = config.atm_from_spot(self._spot)
        self._cum_volumes: dict = {}   # strike → cumulative volumes for VWAP

        logger.info("MockMarketState init: symbol=%s spot=%.0f bias=%s",
                    self.symbol, self._spot, self._session_bias)

    def generate_snapshot(self) -> tuple[dict, float]:
        self._tick += 1
        self._evolve_spot()

        atm = self.config.atm_from_spot(self._spot)
        strikes = self._generate_strike_range(atm)
        chain = {}

        for s in strikes:
            distance = abs(s - atm) // self.gap
            chain[s] = self._generate_strike_data(s, atm, distance)

        return chain, round(self._spot, 2)

    def _evolve_spot(self) -> None:
        """Simulate realistic intraday price movement."""
        t = self._tick
        # Morning volatility, afternoon consolidation
        vol = 0.0008 if t < 30 else 0.0004
        drift = 0.0
        if self._session_bias == "BULLISH":
            drift = 0.0001
        elif self._session_bias == "BEARISH":
            drift = -0.0001

        # Add a VWAP touch around tick 40–50
        if 38 <= t <= 42:
            drift += -0.0003   # brief pullback toward VWAP

        change = self._spot * (drift + random.gauss(0, vol))
        self._spot = max(self._spot + change, 100.0)

    def _generate_strike_range(self, atm: int) -> list[int]:
        r = 10   # show ±10 strikes around ATM
        return [atm + i * self.gap for i in range(-r, r + 1)]

    def _generate_strike_data(self, strike: int, atm: int, distance: int) -> dict:
        """Generate realistic OI and price data for one strike."""
        # OTM puts at and below ATM get more OI (support writing)
        is_put_heavy = (
            self._session_bias == "BULLISH" and strike <= atm
            or self._session_bias == "BEARISH" and strike >= atm
        )

        base_oi = max(5000, 500_000 // (1 + distance * 2))
        put_oi_mult = 1.6 if is_put_heavy else 0.8
        call_oi_mult = 0.8 if is_put_heavy else 1.6

        put_oi = int(base_oi * put_oi_mult * random.uniform(0.85, 1.15))
        call_oi = int(base_oi * call_oi_mult * random.uniform(0.85, 1.15))

        # COI = fraction of total OI added today
        put_coi = int(put_oi * random.uniform(0.05, 0.25))
        call_coi = int(call_oi * random.uniform(0.05, 0.25))

        # Occasionally, unwinding (negative COI)
        if random.random() < 0.1:
            put_coi = -abs(put_coi) // 3
        if random.random() < 0.1:
            call_coi = -abs(call_coi) // 3

        # Option premiums — realistic for NIFTY ~24200 range
        # ATM options ~100-150, each strike away loses ~30-50
        atm_base = self._spot * 0.006   # ~145 for NIFTY at 24200
        decay = max(0.05, atm_base - distance * (atm_base * 0.35))
        moneyness_pts = self._spot - strike
        intrinsic_call = max(0.0, moneyness_pts)
        intrinsic_put = max(0.0, -moneyness_pts)
        call_ltp = max(0.5, intrinsic_call + decay * random.uniform(0.8, 1.2))
        put_ltp = max(0.5, intrinsic_put + decay * random.uniform(0.8, 1.2))

        return {
            "strike": strike,
            "put_oi": put_oi,
            "call_oi": call_oi,
            "put_coi": put_coi,
            "call_coi": call_coi,
            "put_ltp": round(put_ltp, 2),
            "call_ltp": round(call_ltp, 2),
            "put_vol": int(put_oi * random.uniform(0.1, 0.4)),
            "call_vol": int(call_oi * random.uniform(0.1, 0.4)),
            "put_iv": round(random.uniform(10, 25), 2),
            "call_iv": round(random.uniform(10, 25), 2),
        }

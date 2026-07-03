"""
core/pcr_engine.py — PCR Calculation Engine.

Strategy Rules:
  1. Use CHANGE in Open Interest (COI = today's OI − previous day's OI)
     NOT cumulative / total OI.
  2. Calculate three versions for cross-confirmation:
     - ATM Only  : just the single locked ATM strike
     - ATM ±1    : 3 strikes on each side (put/call)
     - ATM ±2    : 5 strikes on each side (default for non-expiry)
  3. On expiry day, use ATM ±1 instead of ±2.
  4. PCR = Sum(Put COI) / Sum(Call COI) for the given strike range.

Interpretation:
  - PCR > 1.2  → More puts written → bullish (support building)
  - PCR < 0.8  → More calls written → bearish (resistance building)
  - 0.8–1.2    → Neutral / range
"""
from __future__ import annotations
import math
from dataclasses import dataclass
from typing import Optional

from core.config import Config
from utils.logger import get_logger

logger = get_logger(__name__)

# PCR reading thresholds
VERY_BULLISH = 1.5
BULLISH = 1.2
NEUTRAL_HIGH = 1.2
NEUTRAL_LOW = 0.8
BEARISH = 0.8
VERY_BEARISH = 0.5


@dataclass
class PCRResult:
    """Full PCR snapshot for one timestamp."""
    timestamp: str
    atm_strike: int
    spot_price: float

    # Three PCR versions
    pcr_atm0: Optional[float]    # ATM only
    pcr_atm1: Optional[float]    # ATM ±1
    pcr_atm2: Optional[float]    # ATM ±2

    # Raw COI sums (used for diagnostics)
    put_coi_atm0: float = 0.0
    call_coi_atm0: float = 0.0
    put_coi_atm1: float = 0.0
    call_coi_atm1: float = 0.0
    put_coi_atm2: float = 0.0
    call_coi_atm2: float = 0.0

    # Derived
    oi_imbalance: float = 0.0    # (put_coi − call_coi) / (put_coi + call_coi)
    net_oi_flow: float = 0.0     # put_coi − call_coi (signed)

    @property
    def bias(self) -> str:
        """Return directional bias from ATM±2 PCR (or ±1 if ±2 unavailable)."""
        pcr = self.pcr_atm2 or self.pcr_atm1 or self.pcr_atm0
        if pcr is None:
            return "NEUTRAL"
        if pcr >= VERY_BULLISH:
            return "VERY_BULLISH"
        if pcr >= BULLISH:
            return "BULLISH"
        if pcr <= VERY_BEARISH:
            return "VERY_BEARISH"
        if pcr <= BEARISH:
            return "BEARISH"
        return "NEUTRAL"

    @property
    def confirmation_score(self) -> int:
        """
        0–3: how many of the three PCR versions agree with the primary bias.
        Higher = more institutional conviction.
        """
        primary = self.bias
        score = 0
        for pcr in [self.pcr_atm0, self.pcr_atm1, self.pcr_atm2]:
            if pcr is None:
                continue
            if "BULLISH" in primary and pcr >= BULLISH:
                score += 1
            elif "BEARISH" in primary and pcr <= BEARISH:
                score += 1
            elif primary == "NEUTRAL" and BEARISH < pcr < BULLISH:
                score += 1
        return score

    def to_dict(self) -> dict:
        return {
            "timestamp": self.timestamp,
            "atm_strike": self.atm_strike,
            "spot_price": self.spot_price,
            "pcr_atm0": self.pcr_atm0,
            "pcr_atm1": self.pcr_atm1,
            "pcr_atm2": self.pcr_atm2,
            "put_coi_atm0": self.put_coi_atm0,
            "call_coi_atm0": self.call_coi_atm0,
            "put_coi_atm1": self.put_coi_atm1,
            "call_coi_atm1": self.call_coi_atm1,
            "put_coi_atm2": self.put_coi_atm2,
            "call_coi_atm2": self.call_coi_atm2,
            "oi_imbalance": self.oi_imbalance,
            "net_oi_flow": self.net_oi_flow,
            "bias": self.bias,
            "confirmation_score": self.confirmation_score,
        }


class PCREngine:
    """
    Stateless PCR calculator. Call calculate() on each new option chain snapshot.
    """

    def calculate(
        self,
        option_chain: dict,
        atm_strike: int,
        config: Config,
        timestamp: str = "",
        spot_price: float = 0.0,
    ) -> PCRResult:
        """
        Main entry point.

        Parameters
        ----------
        option_chain : dict
            Keyed by strike (int).
            Each value: {"put_coi": float, "call_coi": float, ...}
        atm_strike : int
            The locked ATM strike (stays fixed all day).
        config : Config
        timestamp : str
        spot_price : float

        Returns
        -------
        PCRResult
        """
        gap = config.strike_gap

        # ── ATM only ────────────────────────────────────────────────────
        p0, c0 = self._sum_range(option_chain, [atm_strike])
        pcr0 = self._safe_div(p0, c0)

        # ── ATM ±1 ──────────────────────────────────────────────────────
        strikes_1 = [atm_strike + i * gap for i in (-1, 0, 1)]
        p1, c1 = self._sum_range(option_chain, strikes_1)
        pcr1 = self._safe_div(p1, c1)

        # ── ATM ±2 (or ±1 on expiry) ────────────────────────────────────
        r = config.pcr_strike_range
        strikes_2 = [atm_strike + i * gap for i in range(-r, r + 1)]
        p2, c2 = self._sum_range(option_chain, strikes_2)
        pcr2 = self._safe_div(p2, c2)

        # ── OI imbalance & net flow ──────────────────────────────────────
        total = p2 + c2
        imbalance = (p2 - c2) / total if total > 0 else 0.0
        net_flow = p2 - c2

        result = PCRResult(
            timestamp=timestamp,
            atm_strike=atm_strike,
            spot_price=spot_price,
            pcr_atm0=pcr0,
            pcr_atm1=pcr1,
            pcr_atm2=pcr2,
            put_coi_atm0=p0, call_coi_atm0=c0,
            put_coi_atm1=p1, call_coi_atm1=c1,
            put_coi_atm2=p2, call_coi_atm2=c2,
            oi_imbalance=imbalance,
            net_oi_flow=net_flow,
        )

        logger.debug(
            "PCR calc | ATM=%d | pcr0=%.3f pcr1=%.3f pcr2=%.3f | bias=%s | score=%d",
            atm_strike, pcr0 or 0, pcr1 or 0, pcr2 or 0,
            result.bias, result.confirmation_score,
        )

        return result

    # ── Private helpers ───────────────────────────────────────────────────

    @staticmethod
    def _sum_range(
        option_chain: dict, strikes: list[int]
    ) -> tuple[float, float]:
        """Sum Put COI and Call COI across the given strikes."""
        put_total = 0.0
        call_total = 0.0
        for s in strikes:
            row = option_chain.get(s)
            if row is None:
                continue
            put_total += max(0.0, float(row.get("put_coi", 0) or 0))
            call_total += max(0.0, float(row.get("call_coi", 0) or 0))
        return put_total, call_total

    @staticmethod
    def _safe_div(numerator: float, denominator: float) -> Optional[float]:
        if denominator == 0 or math.isnan(denominator):
            return None
        result = numerator / denominator
        if math.isinf(result) or math.isnan(result):
            return None
        return round(result, 4)


# ── Utility: PCR trend classifier ─────────────────────────────────────────

def classify_pcr_trend(pcr_series: list[float], window: int = 5) -> str:
    """
    Given a time-ordered list of PCR values, classify the recent trend.
    Returns: "RISING", "FALLING", "FLAT"
    """
    if len(pcr_series) < window:
        return "FLAT"
    recent = pcr_series[-window:]
    slope = (recent[-1] - recent[0]) / window
    if slope > 0.02:
        return "RISING"
    if slope < -0.02:
        return "FALLING"
    return "FLAT"


def pcr_momentum(pcr_series: list[float], window: int = 3) -> float:
    """Rate of change of PCR over `window` candles."""
    if len(pcr_series) < window + 1:
        return 0.0
    return pcr_series[-1] - pcr_series[-(window + 1)]

"""
signals/oi_analytics.py — Open Interest Analytics Module.

Computes enhanced OI metrics beyond basic PCR:

1. OI Momentum      : Rate of change of COI over N candles
2. OI Imbalance     : (Put COI − Call COI) / (Put COI + Call COI)  [-1, +1]
3. Net OI Flow      : Cumulative (Put COI − Call COI) across the session
4. Volume Ratio     : Put volume / Call volume (confirms OI signal)
5. OI Velocity      : Second derivative of OI — acceleration of positioning
6. Strike Dominance : Which strikes have the most COI activity (institutional levels)
"""
from __future__ import annotations
from collections import deque
from dataclasses import dataclass, field
from typing import Optional

import statistics

from utils.logger import get_logger

logger = get_logger(__name__)


@dataclass
class OISnapshot:
    timestamp: str
    atm_strike: int
    put_coi: float
    call_coi: float
    put_vol: float
    call_vol: float

    @property
    def net_flow(self) -> float:
        return self.put_coi - self.call_coi

    @property
    def imbalance(self) -> float:
        total = self.put_coi + self.call_coi
        return (self.put_coi - self.call_coi) / total if total > 0 else 0.0

    @property
    def volume_ratio(self) -> Optional[float]:
        return self.put_vol / self.call_vol if self.call_vol > 0 else None


@dataclass
class OIAnalyticsResult:
    timestamp: str

    # Core
    oi_imbalance: float           # [-1, +1]
    net_oi_flow: float            # put_coi - call_coi
    volume_ratio: Optional[float] # put_vol / call_vol

    # Trend / momentum
    put_coi_momentum: float       # slope of put COI over window
    call_coi_momentum: float
    net_flow_cumulative: float    # session cumulative net flow

    # Acceleration (second derivative)
    oi_velocity: float            # change in net_flow momentum

    # Interpretation
    oi_bias: str                  # "BULLISH", "BEARISH", "NEUTRAL"
    strength: str                 # "STRONG", "MODERATE", "WEAK"

    def to_dict(self) -> dict:
        return {
            "timestamp": self.timestamp,
            "oi_imbalance": round(self.oi_imbalance, 4),
            "net_oi_flow": self.net_oi_flow,
            "volume_ratio": round(self.volume_ratio, 3) if self.volume_ratio else None,
            "put_coi_momentum": round(self.put_coi_momentum, 1),
            "call_coi_momentum": round(self.call_coi_momentum, 1),
            "net_flow_cumulative": self.net_flow_cumulative,
            "oi_velocity": round(self.oi_velocity, 1),
            "oi_bias": self.oi_bias,
            "strength": self.strength,
        }


class OIAnalytics:
    """
    Stateful OI analytics engine.
    Call update() on each new snapshot; it accumulates session history.
    """

    def __init__(self, momentum_window: int = 5) -> None:
        self._window = momentum_window
        self._history: deque[OISnapshot] = deque(maxlen=100)
        self._cum_net_flow: float = 0.0
        self._prev_momentum: float = 0.0

    # ── Public API ────────────────────────────────────────────────────────

    def update(
        self,
        option_chain: dict,
        atm_strike: int,
        timestamp: str,
        strike_range: list[int],
    ) -> OIAnalyticsResult:
        """
        Parameters
        ----------
        option_chain : dict — keyed by strike (int)
        atm_strike   : int — locked ATM
        timestamp    : str
        strike_range : list[int] — strikes to include (e.g. ATM ±2)
        """
        # Aggregate across the strike range
        put_coi_total = 0.0
        call_coi_total = 0.0
        put_vol_total = 0.0
        call_vol_total = 0.0

        for s in strike_range:
            row = option_chain.get(s)
            if row is None:
                continue
            put_coi_total += float(row.get("put_coi", 0) or 0)
            call_coi_total += float(row.get("call_coi", 0) or 0)
            put_vol_total += float(row.get("put_vol", 0) or 0)
            call_vol_total += float(row.get("call_vol", 0) or 0)

        snap = OISnapshot(
            timestamp=timestamp,
            atm_strike=atm_strike,
            put_coi=put_coi_total,
            call_coi=call_coi_total,
            put_vol=put_vol_total,
            call_vol=call_vol_total,
        )
        self._history.append(snap)
        self._cum_net_flow += snap.net_flow

        # Compute analytics
        put_mom = self._momentum([s.put_coi for s in self._history])
        call_mom = self._momentum([s.call_coi for s in self._history])
        net_mom = self._momentum([s.net_flow for s in self._history])

        velocity = net_mom - self._prev_momentum
        self._prev_momentum = net_mom

        bias = self._classify_bias(snap.imbalance, put_mom, call_mom)
        strength = self._classify_strength(abs(snap.imbalance))

        return OIAnalyticsResult(
            timestamp=timestamp,
            oi_imbalance=snap.imbalance,
            net_oi_flow=snap.net_flow,
            volume_ratio=snap.volume_ratio,
            put_coi_momentum=put_mom,
            call_coi_momentum=call_mom,
            net_flow_cumulative=self._cum_net_flow,
            oi_velocity=velocity,
            oi_bias=bias,
            strength=strength,
        )

    def get_dominant_strikes(self, option_chain: dict, top_n: int = 5) -> list[dict]:
        """Return strikes with highest absolute COI activity — likely institutional levels."""
        data = []
        for strike, row in option_chain.items():
            put_coi = abs(float(row.get("put_coi", 0) or 0))
            call_coi = abs(float(row.get("call_coi", 0) or 0))
            total_coi = put_coi + call_coi
            if total_coi > 0:
                data.append({
                    "strike": strike,
                    "put_coi": put_coi,
                    "call_coi": call_coi,
                    "total_coi": total_coi,
                    "type": "PUT_DOMINANT" if put_coi > call_coi else "CALL_DOMINANT",
                })
        data.sort(key=lambda x: x["total_coi"], reverse=True)
        return data[:top_n]

    def reset(self) -> None:
        self._history.clear()
        self._cum_net_flow = 0.0
        self._prev_momentum = 0.0

    # ── Private helpers ───────────────────────────────────────────────────

    def _momentum(self, series: list[float]) -> float:
        if len(series) < 2:
            return 0.0
        recent = list(series)[-self._window:]
        if len(recent) < 2:
            return 0.0
        return recent[-1] - recent[0]

    @staticmethod
    def _classify_bias(imbalance: float, put_mom: float, call_mom: float) -> str:
        # Imbalance > 0 → more puts → bullish support
        if imbalance > 0.15 and put_mom > call_mom:
            return "BULLISH"
        if imbalance < -0.15 and call_mom > put_mom:
            return "BEARISH"
        return "NEUTRAL"

    @staticmethod
    def _classify_strength(abs_imbalance: float) -> str:
        if abs_imbalance >= 0.35:
            return "STRONG"
        if abs_imbalance >= 0.15:
            return "MODERATE"
        return "WEAK"

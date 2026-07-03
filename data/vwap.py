"""
data/vwap.py — VWAP (Volume-Weighted Average Price) Calculator.

Strategy Rule:
  Enter trades ONLY when:
    - Bullish bias: Price approaches VWAP from above, shows rejection
    - Bearish bias: Price approaches VWAP from below, shows rejection

VWAP resets at session start (9:15 AM IST) every day.

Standard VWAP formula:
  VWAP = Σ(Typical Price × Volume) / Σ(Volume)
  Typical Price = (High + Low + Close) / 3
"""
from __future__ import annotations
import datetime
from dataclasses import dataclass, field
from typing import Optional

from utils.logger import get_logger

logger = get_logger(__name__)


@dataclass
class VWAPTick:
    timestamp: datetime.datetime
    open: float
    high: float
    low: float
    close: float
    volume: float

    @property
    def typical_price(self) -> float:
        return (self.high + self.low + self.close) / 3


@dataclass
class VWAPState:
    """Cumulative VWAP state for one session."""
    cum_tp_vol: float = 0.0   # Σ(TP × Vol)
    cum_vol: float = 0.0      # Σ(Vol)
    trade_date: Optional[datetime.date] = None
    ticks: list = field(default_factory=list)

    @property
    def vwap(self) -> Optional[float]:
        if self.cum_vol == 0:
            return None
        return self.cum_tp_vol / self.cum_vol

    # Upper/lower VWAP bands (standard deviation bands)
    @property
    def vwap_std(self) -> float:
        if len(self.ticks) < 2:
            return 0.0
        vwap = self.vwap
        if vwap is None:
            return 0.0
        var = sum((t.typical_price - vwap) ** 2 * t.volume for t in self.ticks)
        return (var / self.cum_vol) ** 0.5 if self.cum_vol > 0 else 0.0

    def band_upper(self, multiplier: float = 1.0) -> Optional[float]:
        v = self.vwap
        return (v + multiplier * self.vwap_std) if v else None

    def band_lower(self, multiplier: float = 1.0) -> Optional[float]:
        v = self.vwap
        return (v - multiplier * self.vwap_std) if v else None


class VWAPCalculator:
    """
    Maintains intraday VWAP state, resets daily.

    Usage:
        calc = VWAPCalculator()
        vwap_now = calc.update(tick)
        is_near = calc.is_near_vwap(spot, buffer_pts=10)
    """

    SESSION_START = datetime.time(9, 15)

    def __init__(self) -> None:
        self._state = VWAPState()

    # ── Public API ────────────────────────────────────────────────────────

    def update(self, tick: VWAPTick) -> Optional[float]:
        """
        Feed one OHLCV tick. Returns current VWAP.
        Auto-resets on new trading day.
        """
        today = tick.timestamp.date()
        if self._state.trade_date is None:
            self._state.trade_date = today
        elif today != self._state.trade_date:
            logger.info("VWAP reset for new day: %s", today)
            self._state = VWAPState(trade_date=today)

        self._state.cum_tp_vol += tick.typical_price * tick.volume
        self._state.cum_vol += tick.volume
        self._state.ticks.append(tick)

        return self._state.vwap

    def update_from_spot(
        self,
        spot: float,
        volume: float,
        timestamp: datetime.datetime,
    ) -> Optional[float]:
        """Convenience update when only spot price and volume are available."""
        tick = VWAPTick(
            timestamp=timestamp,
            open=spot, high=spot, low=spot, close=spot,
            volume=volume,
        )
        return self.update(tick)

    @property
    def vwap(self) -> Optional[float]:
        return self._state.vwap

    @property
    def vwap_upper_1(self) -> Optional[float]:
        return self._state.band_upper(1.0)

    @property
    def vwap_lower_1(self) -> Optional[float]:
        return self._state.band_lower(1.0)

    @property
    def vwap_upper_2(self) -> Optional[float]:
        return self._state.band_upper(2.0)

    @property
    def vwap_lower_2(self) -> Optional[float]:
        return self._state.band_lower(2.0)

    def is_near_vwap(self, price: float, buffer_pts: float = 10.0) -> bool:
        v = self.vwap
        return v is not None and abs(price - v) <= buffer_pts

    def is_above_vwap(self, price: float) -> bool:
        v = self.vwap
        return v is not None and price > v

    def is_below_vwap(self, price: float) -> bool:
        v = self.vwap
        return v is not None and price < v

    def detect_rejection(
        self,
        price_series: list[float],
        direction: str,
        buffer_pts: float = 10.0,
        window: int = 3,
    ) -> bool:
        """
        Detect a VWAP rejection pattern.

        direction="BULLISH"  → price touched VWAP from above, bounced up
        direction="BEARISH"  → price touched VWAP from below, bounced down

        Looks at the last `window` prices.
        """
        v = self.vwap
        if v is None or len(price_series) < window:
            return False

        recent = price_series[-window:]

        if direction == "BULLISH":
            # At least one candle touched VWAP, and last price is recovering above
            touched = any(abs(p - v) <= buffer_pts for p in recent[:-1])
            recovering = recent[-1] > v
            return touched and recovering

        if direction == "BEARISH":
            touched = any(abs(p - v) <= buffer_pts for p in recent[:-1])
            recovering = recent[-1] < v
            return touched and recovering

        return False

    def get_vwap_series(self) -> list[float]:
        """Return the intraday VWAP values (one per tick)."""
        series = []
        cum_tp = 0.0
        cum_v = 0.0
        for tick in self._state.ticks:
            cum_tp += tick.typical_price * tick.volume
            cum_v += tick.volume
            series.append(cum_tp / cum_v if cum_v > 0 else tick.close)
        return series

    def reset(self) -> None:
        self._state = VWAPState()

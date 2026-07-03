"""
core/config.py — Central configuration for the PCR+VWAP Dashboard.
"""
from __future__ import annotations
import datetime
from dataclasses import dataclass, field
from typing import Literal


@dataclass
class Config:
    # ── Index / symbol ──────────────────────────────────────────────────────
    symbol: str = "NIFTY"
    lot_size: int = 50          # NIFTY lot size

    # ── ATM locking ─────────────────────────────────────────────────────────
    atm_lock_time: datetime.time = field(default_factory=lambda: datetime.time(9, 30))
    strike_gap: int = 50        # NIFTY strikes are multiples of 50

    # ── PCR strike width ────────────────────────────────────────────────────
    # Normal day: ATM ±2  |  Expiry: ATM ±1
    pcr_strike_range_normal: int = 2
    pcr_strike_range_expiry: int = 1
    is_expiry_day: bool = False

    # ── Bias window ─────────────────────────────────────────────────────────
    bias_window_start: datetime.time = field(default_factory=lambda: datetime.time(11, 0))
    bias_window_end: datetime.time = field(default_factory=lambda: datetime.time(11, 30))

    # ── PCR thresholds ──────────────────────────────────────────────────────
    pcr_bull_threshold: float = 1.2   # PCR > this → bullish
    pcr_bear_threshold: float = 0.8   # PCR < this → bearish

    # ── VWAP settings ───────────────────────────────────────────────────────
    vwap_touch_buffer_pts: int = 10   # within N points of VWAP counts as a touch
    vwap_rejection_candles: int = 2   # confirm rejection over N candles

    # ── OI momentum ─────────────────────────────────────────────────────────
    oi_momentum_window: int = 5       # candles for OI momentum calculation

    # ── Data / feed ─────────────────────────────────────────────────────────
    refresh_interval: int = 10        # seconds between fetches
    use_mock_data: bool = True        # set False to hit real NSE API
    nse_timeout: int = 10
    max_history_rows: int = 400       # rows kept in memory

    # ── Database ─────────────────────────────────────────────────────────────
    db_path: str = "pcr_vwap.db"

    # ── Backtest ─────────────────────────────────────────────────────────────
    bt_initial_capital: float = 500_000.0
    bt_risk_per_trade_pct: float = 1.0   # 1% of capital per trade

    # ── Signals ──────────────────────────────────────────────────────────────
    signal_confirmation_count: int = 2   # how many filters must agree
    require_vwap_confirmation: bool = True

    @property
    def pcr_strike_range(self) -> int:
        return self.pcr_strike_range_expiry if self.is_expiry_day else self.pcr_strike_range_normal

    @property
    def strikes_each_side(self) -> list[int]:
        r = self.pcr_strike_range
        return list(range(-r, r + 1))   # e.g. [-2,-1,0,1,2]

    def strikes_for_atm(self, atm: int) -> list[int]:
        return [atm + i * self.strike_gap for i in self.strikes_each_side]

    def atm_from_spot(self, spot: float) -> int:
        gap = self.strike_gap
        return int(round(spot / gap) * gap)

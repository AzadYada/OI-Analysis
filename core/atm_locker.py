"""
core/atm_locker.py — ATM Strike Locker.

Strategy Rule:
  Lock the ATM strike at exactly 9:30 AM based on the spot price at that time.
  Keep it fixed for the ENTIRE trading day, regardless of subsequent price movement.
  This prevents "strike drift" that distorts intraday OI comparison.
"""
from __future__ import annotations
import datetime
from typing import Optional

from core.config import Config
from utils.logger import get_logger

logger = get_logger(__name__)


class ATMLocker:
    """
    Manages the daily ATM strike lock.

    Usage:
        locker = ATMLocker()
        atm = locker.maybe_lock(spot_price=22345.5, current_time=now, config=cfg)
        # Returns locked ATM if we're past lock-time, else None
        current_atm = locker.get_locked_atm()  # None until locked
    """

    def __init__(self) -> None:
        self._locked_atm: Optional[int] = None
        self._lock_time: Optional[datetime.datetime] = None
        self._lock_spot: Optional[float] = None
        self._trade_date: Optional[datetime.date] = None

    # ── Public API ────────────────────────────────────────────────────────

    def maybe_lock(
        self,
        spot_price: float,
        current_time: datetime.datetime,
        config: Config,
    ) -> Optional[int]:
        """
        Called every tick. Locks ATM when time >= atm_lock_time (default 9:30).
        Resets automatically on a new calendar day.

        Returns the locked ATM strike (int) or None if not yet locked.
        """
        today = current_time.date()

        # Reset on new trading day
        if self._trade_date is not None and today != self._trade_date:
            self._reset()

        if self._locked_atm is not None:
            return self._locked_atm   # already locked

        # Check if we've reached the lock time
        lock_dt = datetime.datetime.combine(today, config.atm_lock_time)
        if current_time >= lock_dt:
            atm = config.atm_from_spot(spot_price)
            self._locked_atm = atm
            self._lock_time = current_time
            self._lock_spot = spot_price
            self._trade_date = today
            logger.info(
                "ATM LOCKED: strike=%d  spot=%.2f  time=%s",
                atm, spot_price, current_time.strftime("%H:%M:%S"),
            )
            return atm

        return None   # before lock time

    def get_locked_atm(self) -> Optional[int]:
        return self._locked_atm

    def is_locked(self) -> bool:
        return self._locked_atm is not None

    def lock_info(self) -> dict:
        return {
            "atm_strike": self._locked_atm,
            "lock_time": self._lock_time,
            "lock_spot": self._lock_spot,
            "trade_date": self._trade_date,
        }

    def force_lock(self, strike: int, spot: float, ts: datetime.datetime) -> None:
        """Manually lock — used for replay mode or testing."""
        self._locked_atm = strike
        self._lock_time = ts
        self._lock_spot = spot
        self._trade_date = ts.date()

    # ── Private ───────────────────────────────────────────────────────────

    def _reset(self) -> None:
        logger.info("ATMLocker reset for new trading day")
        self._locked_atm = None
        self._lock_time = None
        self._lock_spot = None
        self._trade_date = None

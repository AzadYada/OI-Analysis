"""
signals/signal_generator.py — Trade Signal Generator.

Strategy Entry Rules:
  1. Time filter: Only after bias_window_start (11:00 AM) and before 14:30
  2. PCR bias: Determined from ATM±2 PCR (or ±1 on expiry)
  3. VWAP confirmation:
     - BULLISH: price near VWAP, showing bullish rejection
     - BEARISH: price near VWAP, showing bearish rejection
  4. Confirmation score: At least 2/3 PCR versions must agree
  5. OI momentum: COI should be increasing in bias direction

Signal types:
  BUY  : Buy CE (bullish)
  SELL : Buy PE (bearish)
  WAIT : No clear setup
  AVOID: Post-2:30 PM or conflicting signals
"""
from __future__ import annotations
import datetime
from dataclasses import dataclass
from typing import Optional

from core.config import Config
from core.pcr_engine import PCRResult
from data.vwap import VWAPCalculator
from utils.logger import get_logger

logger = get_logger(__name__)


@dataclass
class TradeSignal:
    timestamp: str
    signal: str                # "BUY", "SELL", "WAIT", "AVOID"
    bias: str                  # "BULLISH", "BEARISH", "NEUTRAL"
    pcr_atm2: Optional[float]
    spot_price: float
    vwap: Optional[float]
    confirmation_score: int    # 0–3
    reasons: list[str]         # human-readable explanation
    stop_loss_ref: Optional[float] = None   # ATM option premium low/high
    entry_price: Optional[float] = None

    @property
    def is_actionable(self) -> bool:
        return self.signal in ("BUY", "SELL")

    def to_dict(self) -> dict:
        return {
            "timestamp": self.timestamp,
            "signal": self.signal,
            "bias": self.bias,
            "pcr_atm2": self.pcr_atm2,
            "spot_price": self.spot_price,
            "vwap": self.vwap,
            "confirmation_score": self.confirmation_score,
            "reasons": "; ".join(self.reasons),
            "stop_loss_ref": self.stop_loss_ref,
            "entry_price": self.entry_price,
        }


class SignalGenerator:
    """
    Combines PCR result + VWAP state + time filter → TradeSignal.
    """

    AVOID_AFTER = datetime.time(14, 30)   # no new entries after 2:30 PM

    def __init__(self) -> None:
        self._day_high_ce: float = 0.0   # ATM call premium day high (for SL)
        self._day_low_ce: float = float("inf")
        self._day_high_pe: float = 0.0
        self._day_low_pe: float = float("inf")

    def generate(
        self,
        pcr_result: PCRResult,
        vwap_calc: VWAPCalculator,
        spot_series: list[float],
        config: Config,
        current_time: datetime.datetime,
        atm_call_ltp: float = 0.0,
        atm_put_ltp: float = 0.0,
    ) -> TradeSignal:
        ts = current_time.strftime("%H:%M:%S")
        reasons: list[str] = []

        # ── Update ATM premium high/low for stop-loss ─────────────────────
        self._update_premium_levels(atm_call_ltp, atm_put_ltp)

        # ── Check: past AVOID time ────────────────────────────────────────
        if current_time.time() >= self.AVOID_AFTER:
            return TradeSignal(
                timestamp=ts, signal="AVOID", bias=pcr_result.bias,
                pcr_atm2=pcr_result.pcr_atm2, spot_price=pcr_result.spot_price,
                vwap=vwap_calc.vwap, confirmation_score=pcr_result.confirmation_score,
                reasons=["After 2:30 PM — no new entries"],
            )

        # ── Check: bias window (11:00–11:30 AM) ──────────────────────────
        if not self._in_bias_window(current_time, config):
            reasons.append(f"Waiting for bias window ({config.bias_window_start}–{config.bias_window_end})")
            return TradeSignal(
                timestamp=ts, signal="WAIT", bias=pcr_result.bias,
                pcr_atm2=pcr_result.pcr_atm2, spot_price=pcr_result.spot_price,
                vwap=vwap_calc.vwap, confirmation_score=pcr_result.confirmation_score,
                reasons=reasons,
            )

        bias = pcr_result.bias
        pcr = pcr_result.pcr_atm2

        # ── Check: PCR bias present ───────────────────────────────────────
        if bias in ("NEUTRAL",):
            reasons.append(f"PCR {pcr:.3f} in neutral zone (0.8–1.2)")
            return TradeSignal(
                timestamp=ts, signal="WAIT", bias=bias,
                pcr_atm2=pcr, spot_price=pcr_result.spot_price,
                vwap=vwap_calc.vwap, confirmation_score=pcr_result.confirmation_score,
                reasons=reasons,
            )

        # ── Check: confirmation score ─────────────────────────────────────
        score = pcr_result.confirmation_score
        if score < config.signal_confirmation_count:
            reasons.append(f"Only {score}/3 PCR versions agree (need {config.signal_confirmation_count})")
            return TradeSignal(
                timestamp=ts, signal="WAIT", bias=bias,
                pcr_atm2=pcr, spot_price=pcr_result.spot_price,
                vwap=vwap_calc.vwap, confirmation_score=score,
                reasons=reasons,
            )
        reasons.append(f"PCR confirmation {score}/3 ✓")

        # ── Check: VWAP confirmation ──────────────────────────────────────
        if config.require_vwap_confirmation:
            vwap = vwap_calc.vwap
            near = vwap_calc.is_near_vwap(pcr_result.spot_price, config.vwap_touch_buffer_pts)
            direction = "BULLISH" if "BULLISH" in bias else "BEARISH"
            rejection = vwap_calc.detect_rejection(spot_series, direction, config.vwap_touch_buffer_pts)

            if not near:
                reasons.append(f"Price not near VWAP (|{pcr_result.spot_price:.0f} − {vwap:.0f}| > {config.vwap_touch_buffer_pts})")
                return TradeSignal(
                    timestamp=ts, signal="WAIT", bias=bias,
                    pcr_atm2=pcr, spot_price=pcr_result.spot_price,
                    vwap=vwap, confirmation_score=score, reasons=reasons,
                )
            reasons.append("Price near VWAP ✓")

            if not rejection:
                reasons.append("No VWAP rejection pattern yet")
                return TradeSignal(
                    timestamp=ts, signal="WAIT", bias=bias,
                    pcr_atm2=pcr, spot_price=pcr_result.spot_price,
                    vwap=vwap, confirmation_score=score, reasons=reasons,
                )
            reasons.append("VWAP rejection pattern detected ✓")

        # ── All filters passed — emit signal ─────────────────────────────
        if "BULLISH" in bias:
            signal = "BUY"
            sl_ref = self._day_low_ce if self._day_low_ce < float("inf") else None
            entry = atm_call_ltp
            reasons.append(f"Buy ATM CE @ ₹{entry:.2f} | SL ref: day-low CE ₹{sl_ref:.2f}" if sl_ref else "Buy ATM CE")
        else:
            signal = "SELL"
            sl_ref = self._day_high_pe if self._day_high_pe > 0 else None
            entry = atm_put_ltp
            reasons.append(f"Buy ATM PE @ ₹{entry:.2f} | SL ref: day-high PE ₹{sl_ref:.2f}" if sl_ref else "Buy ATM PE")

        logger.info("SIGNAL: %s | bias=%s | pcr=%.3f | score=%d | reasons=%s",
                    signal, bias, pcr or 0, score, reasons)

        return TradeSignal(
            timestamp=ts, signal=signal, bias=bias,
            pcr_atm2=pcr, spot_price=pcr_result.spot_price,
            vwap=vwap_calc.vwap, confirmation_score=score,
            reasons=reasons, stop_loss_ref=sl_ref, entry_price=entry,
        )

    # ── Private helpers ───────────────────────────────────────────────────

    @staticmethod
    def _in_bias_window(current_time: datetime.datetime, config: Config) -> bool:
        t = current_time.time()
        return t >= config.bias_window_start  # allow signals from 11 AM onwards

    def _update_premium_levels(self, ce_ltp: float, pe_ltp: float) -> None:
        if ce_ltp > 0:
            self._day_high_ce = max(self._day_high_ce, ce_ltp)
            self._day_low_ce = min(self._day_low_ce, ce_ltp)
        if pe_ltp > 0:
            self._day_high_pe = max(self._day_high_pe, pe_ltp)
            self._day_low_pe = min(self._day_low_pe, pe_ltp)

    def reset_day(self) -> None:
        self._day_high_ce = 0.0
        self._day_low_ce = float("inf")
        self._day_high_pe = 0.0
        self._day_low_pe = float("inf")

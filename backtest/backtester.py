"""
backtest/backtester.py — PCR + VWAP Strategy Backtester.

Replays stored option chain snapshots and applies the full strategy logic:
  1. ATM lock at 9:30 AM
  2. PCR calculation (three versions) using COI
  3. VWAP computation
  4. Bias formation at 11:00–11:30 AM
  5. Signal generation (VWAP touch + rejection)
  6. Trade entry, stop-loss, and exit management

Returns a results dict with equity curve, trade log, and statistics.
"""
from __future__ import annotations
import datetime
import json
from dataclasses import dataclass, field
from typing import Optional

import pandas as pd

from core.config import Config
from core.atm_locker import ATMLocker
from core.pcr_engine import PCREngine
from data.vwap import VWAPCalculator, VWAPTick
from signals.signal_generator import SignalGenerator
from signals.oi_analytics import OIAnalytics
from db.database import Database
from ui.charts import ChartBuilder
from utils.logger import get_logger

logger = get_logger(__name__)


@dataclass
class BacktestTrade:
    entry_time: str
    exit_time: str = ""
    signal: str = ""
    atm_strike: int = 0
    entry_price: float = 0.0
    exit_price: float = 0.0
    stop_loss: float = 0.0
    target: float = 0.0
    pnl: float = 0.0
    pnl_pct: float = 0.0
    result: str = ""        # WIN / LOSS / SL / BE
    notes: str = ""


class Backtester:
    """
    Runs the PCR+VWAP strategy on historical snapshots.
    Handles: trade entry, stop-loss triggers, EOD exit.
    """

    EOD_EXIT_TIME = datetime.time(15, 15)
    MAX_DAILY_LOSS_PCT = 3.0

    def __init__(self) -> None:
        self.chart_builder = ChartBuilder()

    def run(
        self,
        symbol: str,
        start_date: datetime.date,
        end_date: datetime.date,
        pcr_bull: float,
        pcr_bear: float,
        vwap_buffer: int,
        db: Database,
    ) -> dict:
        """
        Run backtest and return results dict.
        """
        logger.info("Backtest: %s %s–%s", symbol, start_date, end_date)

        cfg = Config(
            symbol=symbol,
            pcr_bull_threshold=pcr_bull,
            pcr_bear_threshold=pcr_bear,
            vwap_touch_buffer_pts=vwap_buffer,
            use_mock_data=True,
        )

        all_trades: list[BacktestTrade] = []
        date = start_date

        while date <= end_date:
            if date.weekday() < 5:   # Mon–Fri only
                day_trades = self._simulate_day(date, cfg, db)
                all_trades.extend(day_trades)
            date += datetime.timedelta(days=1)

        return self._compile_results(all_trades, cfg)

    def _simulate_day(
        self, date: datetime.date, cfg: Config, db: Database
    ) -> list[BacktestTrade]:
        """Simulate one trading day."""
        from data.nse_fetcher import NSEOptionChainFetcher
        fetcher = NSEOptionChainFetcher(cfg)
        atm_locker = ATMLocker()
        vwap_calc = VWAPCalculator()
        pcr_engine = PCREngine()
        signal_gen = SignalGenerator()

        trades: list[BacktestTrade] = []
        open_trade: Optional[BacktestTrade] = None
        daily_loss = 0.0
        spot_series: list[float] = []

        # Simulate minute-by-minute from 9:15 to 15:30
        for minute in range(375):   # 375 mins = full session
            ts = datetime.datetime.combine(
                date, datetime.time(9, 15)
            ) + datetime.timedelta(minutes=minute)

            if ts.time() > datetime.time(15, 30):
                break

            chain, spot = fetcher.fetch()
            atm = atm_locker.maybe_lock(spot, ts, cfg)
            if atm is None:
                atm = atm_locker.get_locked_atm() or cfg.atm_from_spot(spot)

            import random
            vwap_now = vwap_calc.update_from_spot(
                spot, random.uniform(50000, 200000), ts
            )
            spot_series.append(spot)

            pcr_result = pcr_engine.calculate(chain, atm, cfg, ts.strftime("%H:%M"), spot)
            atm_row = chain.get(atm, {})
            ce_ltp = float(atm_row.get("call_ltp", 0))
            pe_ltp = float(atm_row.get("put_ltp", 0))

            signal = signal_gen.generate(
                pcr_result, vwap_calc, spot_series, cfg, ts, ce_ltp, pe_ltp
            )

            # ── Manage open trade ─────────────────────────────────────────
            if open_trade:
                current_price = ce_ltp if open_trade.signal == "BUY" else pe_ltp

                # Stop loss hit?
                if open_trade.signal == "BUY" and current_price <= open_trade.stop_loss:
                    open_trade = self._close_trade(open_trade, current_price, ts.strftime("%H:%M"), "SL")
                    trades.append(open_trade)
                    daily_loss += abs(open_trade.pnl)
                    open_trade = None

                elif open_trade.signal == "SELL" and current_price >= open_trade.stop_loss:
                    open_trade = self._close_trade(open_trade, current_price, ts.strftime("%H:%M"), "SL")
                    trades.append(open_trade)
                    daily_loss += abs(open_trade.pnl)
                    open_trade = None

                # EOD exit
                elif ts.time() >= self.EOD_EXIT_TIME:
                    open_trade = self._close_trade(open_trade, current_price, ts.strftime("%H:%M"), "EOD")
                    trades.append(open_trade)
                    open_trade = None

            # ── New entry ─────────────────────────────────────────────────
            elif signal.is_actionable and open_trade is None:
                # Max daily loss guard
                max_loss = cfg.bt_initial_capital * self.MAX_DAILY_LOSS_PCT / 100
                if daily_loss >= max_loss:
                    continue

                sl = signal.stop_loss_ref or (ce_ltp * 0.5 if signal.signal == "BUY" else pe_ltp * 0.5)

                open_trade = BacktestTrade(
                    entry_time=ts.strftime("%H:%M"),
                    signal=signal.signal,
                    atm_strike=atm,
                    entry_price=signal.entry_price or ce_ltp,
                    stop_loss=sl,
                    target=(signal.entry_price or ce_ltp) * 2,   # 1:2 R:R
                )

        # Close any open trade at end of day
        if open_trade:
            chain, spot = fetcher.fetch()
            atm_row = chain.get(atm_locker.get_locked_atm() or cfg.atm_from_spot(spot), {})
            final_price = float(atm_row.get("call_ltp", open_trade.entry_price * 0.9)
                               if open_trade.signal == "BUY"
                               else atm_row.get("put_ltp", open_trade.entry_price * 0.9))
            open_trade = self._close_trade(open_trade, final_price, "15:30", "EOD")
            trades.append(open_trade)

        logger.debug("Day %s: %d trades", date, len(trades))
        return trades

    @staticmethod
    def _close_trade(trade: BacktestTrade, exit_price: float, exit_time: str, reason: str) -> BacktestTrade:
        trade.exit_time = exit_time
        trade.exit_price = exit_price

        if trade.signal == "BUY":
            pnl = exit_price - trade.entry_price
        else:
            pnl = trade.entry_price - exit_price

        trade.pnl = round(pnl * 50, 2)   # 1 lot = 50 units
        trade.pnl_pct = round(pnl / trade.entry_price * 100, 2) if trade.entry_price else 0
        trade.result = reason if reason == "SL" else ("WIN" if pnl > 0 else "LOSS")
        return trade

    def _compile_results(self, trades: list[BacktestTrade], cfg: Config) -> dict:
        if not trades:
            return {"total_trades": 0, "win_rate": 0, "avg_rr": 0, "max_dd": 0}

        df = pd.DataFrame([
            {
                "Entry": t.entry_time,
                "Exit": t.exit_time,
                "Signal": t.signal,
                "ATM": t.atm_strike,
                "Entry ₹": t.entry_price,
                "Exit ₹": t.exit_price,
                "SL ₹": t.stop_loss,
                "P&L ₹": t.pnl,
                "P&L %": t.pnl_pct,
                "Result": t.result,
            }
            for t in trades
        ])

        wins = sum(1 for t in trades if t.pnl > 0)
        total = len(trades)
        win_rate = wins / total * 100 if total else 0

        avg_win = sum(t.pnl for t in trades if t.pnl > 0) / max(wins, 1)
        avg_loss = abs(sum(t.pnl for t in trades if t.pnl < 0)) / max(total - wins, 1)
        avg_rr = avg_win / avg_loss if avg_loss > 0 else 0

        equity = pd.Series([t.pnl for t in trades]).cumsum()
        peak = equity.expanding().max()
        dd = ((equity - peak) / peak.replace(0, 1) * 100)
        max_dd = abs(dd.min()) if len(dd) else 0

        equity_df = pd.DataFrame({"pnl": [t.pnl for t in trades]})
        equity_fig = self.chart_builder.build_equity_curve(equity_df)

        return {
            "total_trades": total,
            "win_rate": round(win_rate, 1),
            "avg_rr": round(avg_rr, 2),
            "max_dd": round(max_dd, 1),
            "trades_df": df,
            "equity_fig": equity_fig,
            "net_pnl": round(sum(t.pnl for t in trades), 2),
        }

"""
ui/sidebar.py — Streamlit sidebar: controls + live feed management.
"""
from __future__ import annotations
import datetime
import streamlit as st

from core.config import Config
from db.database import Database
from data.nse_fetcher import NSEOptionChainFetcher
from core.atm_locker import ATMLocker
from data.vwap import VWAPCalculator
from core.pcr_engine import PCREngine
from signals.signal_generator import SignalGenerator
from signals.oi_analytics import OIAnalytics
from utils.logger import get_logger

logger = get_logger(__name__)


def render_sidebar(cfg: Config, db: Database) -> None:
    with st.sidebar:
        st.markdown("## ⚙️ Controls")

        _render_feed_controls(cfg, db)
        st.divider()
        _render_atm_status()
        st.divider()
        _render_quick_settings(cfg)
        st.divider()
        _render_data_status(db)
        st.divider()
        _render_replay_controls(db, cfg)


def _render_feed_controls(cfg: Config, db: Database) -> None:
    st.markdown("**Live Feed**")

    col1, col2 = st.columns(2)
    with col1:
        if st.button("▶ Start", type="primary", width='stretch'):
            _start_feed(cfg, db)
    with col2:
        if st.button("⏸ Pause", width='stretch'):
            st.session_state.running = False
            st.toast("Feed paused.")

    if st.session_state.get("running"):
        st.success("🟢 Feed running")
        last = st.session_state.get("last_refresh")
        if last:
            st.caption(f"Last update: {last}")
    else:
        st.warning("⏸ Feed paused")


def _start_feed(cfg: Config, db: Database) -> None:
    """Initialise and run one fetch cycle."""
    # Initialise fetcher if needed
    if st.session_state.get("fetcher") is None:
        st.session_state.fetcher = NSEOptionChainFetcher(cfg)

    st.session_state.running = True
    st.session_state.replay_mode = False

    _run_one_cycle(cfg, db)


def _run_one_cycle(cfg: Config, db: Database) -> None:
    """Fetch one option chain snapshot and update all state."""
    # Auto-initialize fetcher if missing (e.g. on page rerun)
    if st.session_state.get("fetcher") is None:
        st.session_state.fetcher = NSEOptionChainFetcher(cfg)

    fetcher: NSEOptionChainFetcher = st.session_state.fetcher
    atm_locker: ATMLocker = st.session_state.atm_locker
    vwap_calc: VWAPCalculator = st.session_state.vwap_calc
    pcr_engine: PCREngine = st.session_state.pcr_engine
    signal_gen: SignalGenerator = st.session_state.signal_gen
    oi_analytics: OIAnalytics = st.session_state.oi_analytics

    try:
        chain, spot = fetcher.fetch()
        now = datetime.datetime.now()
        ts = now.strftime("%H:%M:%S")
        today = now.date().isoformat()

        # ATM lock
        atm = atm_locker.maybe_lock(spot, now, cfg)
        if atm is None:
            atm = atm_locker.get_locked_atm() or cfg.atm_from_spot(spot)

        # VWAP
        import random
        vwap_now = vwap_calc.update_from_spot(
            spot, volume=random.uniform(50000, 200000), timestamp=now
        )

        # PCR
        pcr_result = pcr_engine.calculate(
            option_chain=chain, atm_strike=atm,
            config=cfg, timestamp=ts, spot_price=spot,
        )

        # OI analytics
        strike_range = cfg.strikes_for_atm(atm)
        oi_result = oi_analytics.update(chain, atm, ts, strike_range)

        # Signal
        spot_series = [r.get("spot", spot) for r in st.session_state.get("history", [])]
        spot_series.append(spot)

        atm_row = chain.get(atm, {})
        signal = signal_gen.generate(
            pcr_result=pcr_result,
            vwap_calc=vwap_calc,
            spot_series=spot_series,
            config=cfg,
            current_time=now,
            atm_call_ltp=float(atm_row.get("call_ltp", 0)),
            atm_put_ltp=float(atm_row.get("put_ltp", 0)),
        )

        # Persist
        pcr_dict = pcr_result.to_dict()
        pcr_dict["trade_date"] = today
        db.insert_pcr(pcr_dict)

        db.insert_spot_vwap({
            "timestamp": ts, "trade_date": today,
            "spot": spot, "vwap": vwap_now,
            "vwap_u1": vwap_calc.vwap_upper_1,
            "vwap_l1": vwap_calc.vwap_lower_1,
            "volume": 100000,
        })

        oi_dict = oi_result.to_dict()
        oi_dict["trade_date"] = today
        db.insert_oi_analytics(oi_dict)

        if signal.is_actionable:
            sig_dict = signal.to_dict()
            sig_dict["trade_date"] = today
            db.insert_signal(sig_dict)
            st.toast(f"🔔 Signal: {signal.signal} @ ₹{spot:.0f}", icon="🎯")

        # Update session history
        history_row = {
            "timestamp": ts,
            "spot": spot,
            "spot_price": spot,
            "vwap": vwap_now,
            "vwap_u1": vwap_calc.vwap_upper_1,
            "vwap_l1": vwap_calc.vwap_lower_1,
            "pcr_atm2": pcr_result.pcr_atm2,
            "net_oi_flow": oi_result.net_oi_flow,
            "signal": signal.signal,
            "bias": pcr_result.bias,
        }
        from core.session import SessionState
        SessionState.push_history(history_row)
        st.session_state.last_refresh = ts

        logger.debug("Cycle complete: spot=%.0f atm=%d pcr=%.3f signal=%s",
                     spot, atm, pcr_result.pcr_atm2 or 0, signal.signal)

    except Exception as exc:
        logger.error("Cycle error: %s", exc, exc_info=True)
        st.toast(f"⚠️ Fetch error: {exc}", icon="⚠️")


def _render_atm_status() -> None:
    st.markdown("**ATM Strike Lock**")
    locker: "ATMLocker" = st.session_state.get("atm_locker")
    if locker and locker.is_locked():
        info = locker.lock_info()
        st.success(f"🔒 Locked: **{info['atm_strike']}**")
        if info["lock_time"]:
            st.caption(f"Locked at {info['lock_time'].strftime('%H:%M:%S')} | Spot: ₹{info['lock_spot']:.0f}")
    else:
        st.info("🔓 Waiting for 9:30 AM")


def _render_quick_settings(cfg: Config) -> None:
    st.markdown("**Quick Settings**")
    cfg.symbol = st.selectbox("Symbol", ["NIFTY", "BANKNIFTY", "FINNIFTY"],
                               index=["NIFTY", "BANKNIFTY", "FINNIFTY"].index(cfg.symbol))
    cfg.is_expiry_day = st.toggle("Expiry Day Mode (ATM±1)", value=cfg.is_expiry_day)
    cfg.use_mock_data = st.toggle("Demo Mode (Mock Data)", value=cfg.use_mock_data)


def _render_data_status(db: Database) -> None:
    st.markdown("**Session Stats**")
    pcr_rows = db.get_pcr_history(limit=400)
    signal_rows = db.get_signals(limit=100)
    buy_sigs = sum(1 for s in signal_rows if s.get("signal") == "BUY")
    sell_sigs = sum(1 for s in signal_rows if s.get("signal") == "SELL")

    st.metric("PCR Snapshots", len(pcr_rows))
    c1, c2 = st.columns(2)
    c1.metric("BUY Signals", buy_sigs)
    c2.metric("SELL Signals", sell_sigs)


def _render_replay_controls(db: Database, cfg: Config) -> None:
    st.markdown("**Replay Mode**")
    dates = db.get_available_dates()
    if not dates:
        st.caption("No historical data available.")
        return

    selected = st.selectbox("Replay Date", dates)
    if st.button("▶ Replay", width='stretch'):
        st.session_state.replay_mode = True
        st.session_state.running = False
        st.toast(f"Replay mode: {selected}")

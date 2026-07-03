"""
PCR + VWAP Intraday Strategy Dashboard
======================================
Main Streamlit application entry point.

Strategy Logic (based on webinar):
  - Use Change in OI (COI), not total OI
  - Lock ATM strike at 9:30 AM; fixed for the day
  - PCR calculated using ATM ±2 strikes (ATM ±1 on expiry)
  - Wait for 11:00–11:30 AM before forming directional bias
  - Enter only when price rejects VWAP in PCR bias direction
  - Stop-loss = day's low/high of the option premium

Enhanced with:
  - Three PCR versions (ATM-only, ±1, ±2) for confirmation
  - VWAP confirmation layer
  - OI momentum, imbalance, net flow
  - PCR trend & volume confirmation
  - SQLite persistence, replay mode, AI explanations
"""

import streamlit as st
import pandas as pd
import plotly.graph_objects as go
from plotly.subplots import make_subplots
import time
import datetime

from core.config import Config
from core.session import SessionState
from data.nse_fetcher import NSEOptionChainFetcher
from data.vwap import VWAPCalculator
from core.atm_locker import ATMLocker
from core.pcr_engine import PCREngine
from signals.signal_generator import SignalGenerator
from signals.oi_analytics import OIAnalytics
from db.database import Database
from ui.charts import ChartBuilder
from ui.sidebar import render_sidebar
from ui.signal_panel import render_signal_panel
from ui.oi_timeline import render_oi_timeline
from ui.ai_explainer import AIExplainer
from backtest.backtester import Backtester
from utils.logger import get_logger

logger = get_logger(__name__)

st.set_page_config(
    page_title="PCR + VWAP Dashboard",
    page_icon="📊",
    layout="wide",
    initial_sidebar_state="expanded",
)

# ── Custom CSS ──────────────────────────────────────────────────────────────
st.markdown("""
<style>
  /* Dark trading terminal palette */
  :root {
    --bg-primary: #0d1117;
    --bg-card: #161b22;
    --bg-accent: #1c2128;
    --text-primary: #e6edf3;
    --text-secondary: #8b949e;
    --green: #3fb950;
    --red: #f85149;
    --yellow: #d29922;
    --blue: #58a6ff;
    --purple: #bc8cff;
    --border: #30363d;
  }
  .stApp { background-color: var(--bg-primary); }
  .metric-card {
    background: var(--bg-card);
    border: 1px solid var(--border);
    border-radius: 8px;
    padding: 16px;
    text-align: center;
  }
  .metric-value { font-size: 2rem; font-weight: 700; }
  .metric-label { font-size: 0.75rem; color: var(--text-secondary); text-transform: uppercase; letter-spacing: 0.08em; }
  .signal-bullish { color: #3fb950; font-weight: 700; }
  .signal-bearish { color: #f85149; font-weight: 700; }
  .signal-neutral { color: #d29922; font-weight: 700; }
  .stTabs [data-baseweb="tab"] { color: var(--text-secondary); }
  .stTabs [aria-selected="true"] { color: var(--text-primary); }
  div[data-testid="stMetricValue"] { font-size: 1.6rem; }
</style>
""", unsafe_allow_html=True)


def init_session():
    """Initialize all session state variables."""
    defaults = {
        "running": False,
        "replay_mode": False,
        "atm_locked": False,
        "atm_strike": None,
        "atm_lock_time": None,
        "history": [],
        "signals": [],
        "last_refresh": None,
        "config": Config(),
        "db": Database(),
        "fetcher": None,
        "vwap_calc": VWAPCalculator(),
        "atm_locker": ATMLocker(),
        "pcr_engine": PCREngine(),
        "signal_gen": SignalGenerator(),
        "oi_analytics": OIAnalytics(),
        "chart_builder": ChartBuilder(),
        "ai_explainer": AIExplainer(),
        "backtester": Backtester(),
        "active_tab": "Live Dashboard",
    }
    for key, val in defaults.items():
        if key not in st.session_state:
            st.session_state[key] = val


def main():
    init_session()
    cfg: Config = st.session_state.config
    db: Database = st.session_state.db

    # ── Header ──────────────────────────────────────────────────────────────
    col_title, col_status, col_time = st.columns([3, 1, 1])
    with col_title:
        st.markdown("## 📊 PCR + VWAP Intraday Dashboard")
        st.caption("NSE Option Chain · Change in OI · ATM-Locked PCR · VWAP Confirmation")
    with col_status:
        status = "🟢 LIVE" if st.session_state.running else "⏸ PAUSED"
        replay = " (REPLAY)" if st.session_state.replay_mode else ""
        st.markdown(f"### {status}{replay}")
    with col_time:
        now = datetime.datetime.now()
        st.metric("IST Time", now.strftime("%H:%M:%S"))
        st.caption(now.strftime("%d %b %Y"))

    st.divider()

    # ── Sidebar ─────────────────────────────────────────────────────────────
    render_sidebar(cfg, db)

    # ── Main Tabs ────────────────────────────────────────────────────────────
    tabs = st.tabs([
        "📈 Live Dashboard",
        "🔢 PCR Analysis",
        "📊 OI Timeline",
        "🎯 Signals",
        "🔁 Backtest",
        "🤖 AI Explainer",
        "⚙️ Settings",
    ])

    with tabs[0]:
        render_live_dashboard(cfg, db)

    with tabs[1]:
        render_pcr_analysis(cfg, db)

    with tabs[2]:
        render_oi_timeline(db, cfg)

    with tabs[3]:
        render_signal_panel(db, cfg)

    with tabs[4]:
        render_backtest_tab(cfg, db)

    with tabs[5]:
        render_ai_explainer_tab(db, cfg)

    with tabs[6]:
        render_settings_tab(cfg)

    # ── Auto-refresh ─────────────────────────────────────────────────────────
    if st.session_state.running and not st.session_state.replay_mode:
        from ui.sidebar import _run_one_cycle
        _run_one_cycle(cfg, db)
        time.sleep(cfg.refresh_interval)
        st.rerun()


# ── Tab renderers ─────────────────────────────────────────────────────────

def render_live_dashboard(cfg: Config, db: Database):
    """Main live dashboard: price chart + PCR gauge + key metrics."""
    from data.nse_fetcher import NSEOptionChainFetcher

    fetcher: NSEOptionChainFetcher = st.session_state.fetcher
    history = st.session_state.history

    # Top KPIs
    k1, k2, k3, k4, k5, k6 = st.columns(6)
    metrics = _get_live_metrics(db, cfg)

    with k1:
        val = metrics.get("spot_price", "–")
        delta = metrics.get("spot_change", None)
        st.metric("Spot Price", f"₹{val:,.2f}" if isinstance(val, float) else val, delta)
    with k2:
        pcr = metrics.get("pcr_atm2", "–")
        color = "🟢" if isinstance(pcr, float) and pcr > 1.2 else ("🔴" if isinstance(pcr, float) and pcr < 0.8 else "🟡")
        st.metric("PCR (ATM±2)", f"{color} {pcr:.3f}" if isinstance(pcr, float) else pcr)
    with k3:
        st.metric("ATM Strike", metrics.get("atm_strike", "–"))
    with k4:
        st.metric("VWAP", f"₹{metrics.get('vwap', 0):,.2f}" if metrics.get("vwap") else "–")
    with k5:
        bias = metrics.get("bias", "NEUTRAL")
        color_map = {"BULLISH": "🟢", "BEARISH": "🔴", "NEUTRAL": "🟡"}
        st.metric("Bias", f"{color_map.get(bias, '🟡')} {bias}")
    with k6:
        st.metric("Signal", metrics.get("signal", "WAIT"))

    st.divider()

    # Main chart + PCR gauge
    col_chart, col_gauge = st.columns([3, 1])

    with col_chart:
        if history:
            df = pd.DataFrame(history)
            fig = st.session_state.chart_builder.build_price_vwap_chart(df)
            st.plotly_chart(fig, width='stretch')
        else:
            st.info("▶ Start the feed to see live price + VWAP chart.")
            _render_demo_chart()

    with col_gauge:
        pcr_val = metrics.get("pcr_atm2")
        if pcr_val:
            fig_gauge = st.session_state.chart_builder.build_pcr_gauge(pcr_val)
            st.plotly_chart(fig_gauge, width='stretch')
        _render_pcr_confirmation_table(metrics)

    # OI bar snapshot
    st.subheader("Open Interest Snapshot (Current)")
    oi_data = db.get_latest_oi_snapshot()
    if oi_data:
        fig_oi = st.session_state.chart_builder.build_oi_bar_chart(oi_data)
        st.plotly_chart(fig_oi, width='stretch')
    else:
        st.caption("No OI snapshot available yet.")


def render_pcr_analysis(cfg: Config, db: Database):
    """Deep PCR analysis: three versions, trend, confirmation."""
    st.subheader("PCR Versions – ATM Only / ATM±1 / ATM±2")

    pcr_history = db.get_pcr_history(limit=200)
    if not pcr_history:
        st.info("No PCR history yet. Start the live feed or run a replay.")
        _render_pcr_explainer()
        return

    df = pd.DataFrame(pcr_history)
    fig = st.session_state.chart_builder.build_pcr_multi_chart(df)
    st.plotly_chart(fig, width='stretch')

    col1, col2 = st.columns(2)
    with col1:
        st.subheader("PCR Trend Analysis")
        fig_trend = st.session_state.chart_builder.build_pcr_trend(df)
        st.plotly_chart(fig_trend, width='stretch')
    with col2:
        st.subheader("PCR Confirmation Score")
        _render_confirmation_score(df)


def render_backtest_tab(cfg: Config, db: Database):
    """Backtesting UI."""
    st.subheader("Strategy Backtester")
    st.caption("Replay historical option chain snapshots with the PCR+VWAP rules.")

    col1, col2, col3 = st.columns(3)
    with col1:
        start_date = st.date_input("Start Date", datetime.date.today() - datetime.timedelta(days=30))
    with col2:
        end_date = st.date_input("End Date", datetime.date.today())
    with col3:
        symbol = st.selectbox("Symbol", ["NIFTY", "BANKNIFTY", "FINNIFTY"])

    col4, col5, col6 = st.columns(3)
    with col4:
        pcr_bull_thresh = st.slider("PCR Bullish Threshold", 0.8, 2.0, 1.2, 0.05)
    with col5:
        pcr_bear_thresh = st.slider("PCR Bearish Threshold", 0.3, 1.2, 0.8, 0.05)
    with col6:
        vwap_buffer = st.slider("VWAP Buffer (pts)", 0, 50, 10)

    if st.button("🚀 Run Backtest", type="primary"):
        with st.spinner("Running backtest…"):
            bt = st.session_state.backtester
            results = bt.run(
                symbol=symbol,
                start_date=start_date,
                end_date=end_date,
                pcr_bull=pcr_bull_thresh,
                pcr_bear=pcr_bear_thresh,
                vwap_buffer=vwap_buffer,
                db=db,
            )
            _render_backtest_results(results)


def render_ai_explainer_tab(db: Database, cfg: Config):
    """AI explanation of current market conditions."""
    st.subheader("🤖 AI Market Explainer")
    st.caption("Get plain-English explanations of current PCR readings and signals.")

    if st.button("Explain Current Setup", type="primary"):
        metrics = _get_live_metrics(db, cfg)
        explainer: AIExplainer = st.session_state.ai_explainer
        with st.spinner("Generating explanation…"):
            explanation = explainer.explain(metrics)
            st.markdown(explanation)

    st.divider()
    st.subheader("Strategy Rules Reference")
    _render_strategy_reference()


def render_settings_tab(cfg: Config):
    """Settings panel."""
    st.subheader("⚙️ Configuration")

    col1, col2 = st.columns(2)
    with col1:
        st.markdown("**Data Settings**")
        cfg.symbol = st.selectbox("Index", ["NIFTY", "BANKNIFTY", "FINNIFTY"], index=["NIFTY","BANKNIFTY","FINNIFTY"].index(cfg.symbol))
        cfg.refresh_interval = st.slider("Refresh Interval (s)", 30, 300, cfg.refresh_interval)
        cfg.use_mock_data = st.toggle("Use Mock/Demo Data", value=cfg.use_mock_data)

    with col2:
        st.markdown("**Strategy Settings**")
        cfg.atm_lock_time = st.time_input("ATM Lock Time", datetime.time(9, 30))
        cfg.bias_window_start = st.time_input("Bias Window Start", datetime.time(11, 0))
        cfg.bias_window_end = st.time_input("Bias Window End", datetime.time(11, 30))
        cfg.pcr_bull_threshold = st.number_input("PCR Bullish Threshold", 0.5, 3.0, cfg.pcr_bull_threshold, 0.05)
        cfg.pcr_bear_threshold = st.number_input("PCR Bearish Threshold", 0.2, 1.5, cfg.pcr_bear_threshold, 0.05)
        cfg.is_expiry_day = st.toggle("Expiry Day (use ATM±1)", value=cfg.is_expiry_day)

    if st.button("Save Settings"):
        st.success("Settings saved.")


# ── Helper renderers ──────────────────────────────────────────────────────

def _get_live_metrics(db: Database, cfg: Config) -> dict:
    latest = db.get_latest_snapshot()
    if not latest:
        return {}
    return latest


def _render_demo_chart():
    import numpy as np
    n = 100
    t = pd.date_range("09:15", periods=n, freq="1min")
    price = 22000 + np.cumsum(np.random.randn(n) * 15)
    vwap = pd.Series(price).expanding().mean().values
    fig = go.Figure()
    fig.add_trace(go.Scatter(x=t, y=price, name="NIFTY", line=dict(color="#58a6ff", width=2)))
    fig.add_trace(go.Scatter(x=t, y=vwap, name="VWAP", line=dict(color="#f0883e", width=1.5, dash="dash")))
    fig.update_layout(
        template="plotly_dark", height=350,
        title="Demo Chart (no live data)",
        paper_bgcolor="#161b22", plot_bgcolor="#0d1117",
        margin=dict(t=40, b=20, l=20, r=20),
    )
    st.plotly_chart(fig, width='stretch')


def _render_pcr_confirmation_table(metrics: dict):
    st.markdown("**PCR Confirmation**")
    data = {
        "Version": ["ATM Only", "ATM ±1", "ATM ±2"],
        "PCR": [
            metrics.get("pcr_atm0", "–"),
            metrics.get("pcr_atm1", "–"),
            metrics.get("pcr_atm2", "–"),
        ],
    }
    df = pd.DataFrame(data)
    st.dataframe(df, width='stretch', hide_index=True)


def _render_pcr_explainer():
    st.markdown("""
**How PCR is calculated in this strategy:**

| Mode | Formula |
|------|---------|
| ATM Only | `Put COI at ATM / Call COI at ATM` |
| ATM ±1 | Sum of Put COI across ATM-1, ATM, ATM+1 / equivalent Calls |
| ATM ±2 | Sum of Put COI across ATM-2…ATM+2 / equivalent Calls |

*On **expiry days**, ATM±1 is used instead of ATM±2 to avoid distortion.*

**COI** = Change in OI (current OI − previous day's OI)
""")


def _render_confirmation_score(df: pd.DataFrame):
    """Show how often all three PCR versions agree."""
    if df.empty:
        return
    agreement = 0
    total = len(df)
    for _, row in df.iterrows():
        vals = [row.get("pcr_atm0"), row.get("pcr_atm1"), row.get("pcr_atm2")]
        vals = [v for v in vals if v is not None]
        if len(vals) == 3:
            if all(v > 1.2 for v in vals) or all(v < 0.8 for v in vals):
                agreement += 1
    pct = (agreement / total * 100) if total else 0
    st.metric("3-Version Agreement", f"{pct:.1f}%", help="% of candles where all three PCR versions agree on direction")


def _render_backtest_results(results: dict):
    if not results:
        st.warning("No results. Ensure historical data is available.")
        return

    c1, c2, c3, c4 = st.columns(4)
    c1.metric("Total Trades", results.get("total_trades", 0))
    c2.metric("Win Rate", f"{results.get('win_rate', 0):.1f}%")
    c3.metric("Avg R:R", f"{results.get('avg_rr', 0):.2f}")
    c4.metric("Max Drawdown", f"{results.get('max_dd', 0):.1f}%")

    trades_df = results.get("trades_df")
    if trades_df is not None and not trades_df.empty:
        st.subheader("Trade Log")
        st.dataframe(trades_df, width='stretch')

        fig = results.get("equity_fig")
        if fig:
            st.plotly_chart(fig, width='stretch')


def _render_strategy_reference():
    st.markdown("""
### PCR + VWAP Strategy — Quick Reference

**Step 1 — ATM Lock (9:30 AM)**
Lock the ATM strike based on spot price at exactly 9:30 AM. Keep this fixed all day regardless of spot movement.

**Step 2 — PCR Calculation**
- Normal day: ATM ±2 strikes (5 strikes total each side)
- Expiry day: ATM ±1 strikes (3 strikes total each side)
- Use **Change in OI** (today's OI − yesterday's OI), NOT cumulative OI

**Step 3 — Bias Window (11:00–11:30 AM)**
Only form a directional view after 11:00 AM when institutional positioning becomes clearer.
- PCR > 1.2 → Bullish bias (more puts being written → support expected)
- PCR < 0.8 → Bearish bias (more calls being written → resistance expected)
- 0.8–1.2 → Neutral / range-bound

**Step 4 — VWAP Confirmation**
- Bullish: Price dips to VWAP, shows rejection (hammer/engulfing), enter long
- Bearish: Price rallies to VWAP, shows rejection (shooting star/engulfing), enter short

**Step 5 — Stop Loss**
- Long trade: Day's low of the ATM Call premium
- Short trade: Day's high of the ATM Put premium

**Enhanced Filters in this Dashboard**
- OI Momentum: Rate of change of COI
- OI Imbalance: (Put COI − Call COI) / (Put COI + Call COI)
- Net OI Flow: Cumulative COI differential
- Volume Confirmation: Options volume ratio
""")


if __name__ == "__main__":
    main()

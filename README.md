# PCR + VWAP Intraday Strategy Dashboard

An open-source, production-quality Python application for NSE options analysis.

## Strategy Logic (from webinar)
- **ATM strike locked at 9:30 AM** — fixed for the entire day
- **Change in OI (COI)** — not total OI — for intraday positioning
- **PCR = Put COI / Call COI** across ATM ±2 strikes (ATM ±1 on expiry days)
- **Bias formed at 11:00–11:30 AM** after institutional positioning clarifies
- **Entry only on VWAP touch + rejection** in the PCR bias direction
- **Stop-loss** = day's low/high of the ATM option premium

## Enhanced Features
- Three PCR versions (ATM-only, ATM±1, ATM±2) for confirmation
- OI Momentum, Imbalance, Net Flow, OI Velocity
- Volume confirmation ratio
- SQLite persistence + session replay
- Plotly live charts with VWAP bands
- AI-powered plain-English market explanations
- Full backtester with equity curve

## Project Structure
```
pcr_vwap_dashboard/
├── app.py                    # Main Streamlit entry point
├── requirements.txt
├── core/
│   ├── config.py             # All strategy parameters
│   ├── session.py            # Session state helpers
│   ├── atm_locker.py         # 9:30 AM ATM lock logic
│   └── pcr_engine.py         # PCR calculation (3 versions)
├── data/
│   ├── nse_fetcher.py        # NSE API + realistic mock fallback
│   └── vwap.py               # VWAP + bands + rejection detection
├── signals/
│   ├── signal_generator.py   # PCR + VWAP → trade signal
│   └── oi_analytics.py       # OI momentum, imbalance, net flow
├── db/
│   └── database.py           # SQLite persistence
├── ui/
│   ├── charts.py             # All Plotly chart builders
│   ├── sidebar.py            # Feed controls + ATM status
│   ├── signal_panel.py       # Signal log UI
│   ├── oi_timeline.py        # OI heatmap timeline
│   └── ai_explainer.py       # Claude-powered explanations
├── backtest/
│   └── backtester.py         # Full strategy backtester
└── utils/
    └── logger.py
```

## Setup & Run

```bash
# 1. Clone / copy this folder
cd pcr_vwap_dashboard

# 2. Install dependencies
pip install -r requirements.txt

# 3. Run
streamlit run app.py
```

Open http://localhost:8501

## Configuration

All strategy parameters are in `core/config.py` and editable live in the Settings tab:

| Parameter | Default | Description |
|-----------|---------|-------------|
| `atm_lock_time` | 09:30 | Strike locked at this time |
| `bias_window_start` | 11:00 | Start forming directional bias |
| `pcr_bull_threshold` | 1.2 | PCR above this → bullish |
| `pcr_bear_threshold` | 0.8 | PCR below this → bearish |
| `is_expiry_day` | False | Use ATM±1 instead of ATM±2 |
| `vwap_touch_buffer_pts` | 10 | "Near VWAP" tolerance in index points |
| `use_mock_data` | True | Use realistic mock data (no NSE auth needed) |

## PCR Interpretation

| PCR | Bias | Meaning |
|-----|------|---------|
| > 1.5 | Very Bullish | Heavy put writing — strong support |
| 1.2–1.5 | Bullish | Put-heavy — upside expected |
| 0.8–1.2 | Neutral | Range-bound — no edge |
| 0.5–0.8 | Bearish | Call-heavy — resistance building |
| < 0.5 | Very Bearish | Aggressive call writing — strong resistance |

## Live NSE Data

Set `use_mock_data = False` in settings. The fetcher uses the public NSE option
chain API with proper browser headers and cookie handling. Note: NSE may throttle
or block requests outside market hours.

## Disclaimer

This software is for **educational and research purposes only**.
It does not constitute financial advice. Options trading involves significant risk.
Always use proper position sizing and risk management.

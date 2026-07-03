"""
ui/signal_panel.py — Signal log and active signal display.
"""
from __future__ import annotations
import streamlit as st
import pandas as pd

from core.config import Config
from db.database import Database


def render_signal_panel(db: Database, cfg: Config) -> None:
    st.subheader("🎯 Trade Signals")

    # Active signal (most recent)
    signals = db.get_signals(limit=1)
    if signals:
        sig = signals[-1]
        _render_active_signal(sig)
    else:
        st.info("No signals generated yet. Start the live feed to begin.")

    st.divider()

    # Signal history table
    st.subheader("Signal History")
    all_signals = db.get_signals(limit=100)
    if not all_signals:
        st.caption("No signal history.")
        return

    df = pd.DataFrame(all_signals)
    keep_cols = ["timestamp", "signal", "bias", "pcr_atm2", "spot_price",
                 "vwap", "confirmation_score", "entry_price", "stop_loss_ref", "reasons"]
    df = df[[c for c in keep_cols if c in df.columns]]

    # Colour signal column
    def _colour_signal(val: str) -> str:
        if val == "BUY":
            return "background-color: #0a1a0a; color: #3fb950"
        if val == "SELL":
            return "background-color: #1a0a0a; color: #f85149"
        return "color: #d29922"

    styled = df.style.applymap(_colour_signal, subset=["signal"])
    st.dataframe(styled, width='stretch')


def _render_active_signal(sig: dict) -> None:
    signal_type = sig.get("signal", "WAIT")
    bias = sig.get("bias", "NEUTRAL")
    pcr = sig.get("pcr_atm2")
    spot = sig.get("spot_price")
    vwap = sig.get("vwap")
    score = sig.get("confirmation_score", 0)
    reasons = sig.get("reasons", "").split("; ")

    color_map = {"BUY": "#3fb950", "SELL": "#f85149", "WAIT": "#d29922", "AVOID": "#8b949e"}
    color = color_map.get(signal_type, "#8b949e")

    st.markdown(f"""
    <div style="background:#161b22; border:1px solid {color}; border-radius:10px; padding:20px; margin-bottom:16px">
      <div style="font-size:2rem; font-weight:700; color:{color}">{signal_type}</div>
      <div style="color:#8b949e; font-size:0.85rem">@ {sig.get('timestamp', '–')}</div>
      <hr style="border-color:#30363d; margin:12px 0">
      <div style="display:flex; gap:32px; flex-wrap:wrap">
        <div><div style="font-size:0.7rem;color:#8b949e">BIAS</div><div style="font-size:1.1rem;color:{color}">{bias}</div></div>
        <div><div style="font-size:0.7rem;color:#8b949e">PCR (ATM±2)</div><div style="font-size:1.1rem">{f"{pcr:.3f}" if pcr else "–"}</div></div>
        <div><div style="font-size:0.7rem;color:#8b949e">SPOT</div><div style="font-size:1.1rem">₹{spot:,.0f}</div></div>
        <div><div style="font-size:0.7rem;color:#8b949e">VWAP</div><div style="font-size:1.1rem">₹{vwap:,.0f}</div></div>
        <div><div style="font-size:0.7rem;color:#8b949e">CONFIRMATION</div><div style="font-size:1.1rem">{score}/3</div></div>
      </div>
    </div>
    """, unsafe_allow_html=True)

    if reasons and reasons[0]:
        st.markdown("**Signal reasoning:**")
        for r in reasons:
            if r.strip():
                st.markdown(f"- {r.strip()}")

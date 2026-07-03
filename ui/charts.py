"""
ui/charts.py — Plotly chart builders for the PCR+VWAP Dashboard.

All charts use a dark terminal colour theme consistent with the UI.
"""
from __future__ import annotations
from typing import Optional

import pandas as pd
import plotly.graph_objects as go
from plotly.subplots import make_subplots

# ── Colour palette ────────────────────────────────────────────────────────
BG = "#0d1117"
CARD = "#161b22"
GREEN = "#3fb950"
RED = "#f85149"
YELLOW = "#d29922"
BLUE = "#58a6ff"
PURPLE = "#bc8cff"
ORANGE = "#f0883e"
TEAL = "#39d353"
GREY = "#8b949e"
BORDER = "#30363d"

LAYOUT_DEFAULTS = dict(
    template="plotly_dark",
    paper_bgcolor=CARD,
    plot_bgcolor=BG,
    font=dict(color="#e6edf3", family="monospace"),
    legend=dict(bgcolor="rgba(0,0,0,0)", bordercolor=BORDER),
)


class ChartBuilder:

    # ── 1. Price + VWAP line chart ────────────────────────────────────────

    def build_price_vwap_chart(self, df: pd.DataFrame) -> go.Figure:
        """
        Input df columns expected: timestamp, spot, vwap, vwap_u1, vwap_l1.
        Optional: signal column with BUY/SELL markers.
        """
        fig = make_subplots(
            rows=2, cols=1, shared_xaxes=True,
            row_heights=[0.75, 0.25],
            subplot_titles=("Price + VWAP", "Net OI Flow"),
            vertical_spacing=0.04,
        )

        x = df.get("timestamp", pd.RangeIndex(len(df)))

        # Spot price
        fig.add_trace(go.Scatter(
            x=x, y=df.get("spot", df.get("spot_price")),
            name="Spot", line=dict(color=BLUE, width=2),
        ), row=1, col=1)

        # VWAP
        if "vwap" in df.columns:
            fig.add_trace(go.Scatter(
                x=x, y=df["vwap"],
                name="VWAP", line=dict(color=ORANGE, width=1.5, dash="dot"),
            ), row=1, col=1)

        # VWAP bands
        for col, name, color in [
            ("vwap_u1", "VWAP+1σ", GREY),
            ("vwap_l1", "VWAP-1σ", GREY),
        ]:
            if col in df.columns:
                fig.add_trace(go.Scatter(
                    x=x, y=df[col], name=name,
                    line=dict(color=color, width=0.8, dash="dash"),
                    opacity=0.5,
                ), row=1, col=1)

        # BUY / SELL markers
        if "signal" in df.columns:
            buys = df[df["signal"] == "BUY"]
            sells = df[df["signal"] == "SELL"]
            if not buys.empty:
                fig.add_trace(go.Scatter(
                    x=buys.get("timestamp", buys.index),
                    y=buys.get("spot", buys.get("spot_price")),
                    mode="markers", name="BUY",
                    marker=dict(symbol="triangle-up", size=12, color=GREEN),
                ), row=1, col=1)
            if not sells.empty:
                fig.add_trace(go.Scatter(
                    x=sells.get("timestamp", sells.index),
                    y=sells.get("spot", sells.get("spot_price")),
                    mode="markers", name="SELL",
                    marker=dict(symbol="triangle-down", size=12, color=RED),
                ), row=1, col=1)

        # Net OI Flow bar
        if "net_oi_flow" in df.columns:
            colors = [GREEN if v >= 0 else RED for v in df["net_oi_flow"]]
            fig.add_trace(go.Bar(
                x=x, y=df["net_oi_flow"], name="Net OI Flow",
                marker_color=colors, opacity=0.8,
            ), row=2, col=1)

        fig.update_layout(
            **LAYOUT_DEFAULTS,
            height=500,
            title="Spot Price + VWAP",
            hovermode="x unified",
            margin=dict(t=40, b=30, l=50, r=20),
        )
        fig.update_xaxes(gridcolor=BORDER, showgrid=True)
        fig.update_yaxes(gridcolor=BORDER, showgrid=True)
        return fig

    # ── 2. PCR gauge ──────────────────────────────────────────────────────

    def build_pcr_gauge(self, pcr_value: float) -> go.Figure:
        color = GREEN if pcr_value >= 1.2 else (RED if pcr_value <= 0.8 else YELLOW)
        fig = go.Figure(go.Indicator(
            mode="gauge+number+delta",
            value=pcr_value,
            number=dict(font=dict(size=36, color=color), suffix=""),
            delta=dict(reference=1.0, relative=False),
            gauge=dict(
                axis=dict(range=[0, 2.5], tickwidth=1, tickcolor=GREY),
                bar=dict(color=color, thickness=0.3),
                bgcolor=BG,
                borderwidth=1,
                bordercolor=BORDER,
                steps=[
                    dict(range=[0, 0.8], color="#1a0a0a"),
                    dict(range=[0.8, 1.2], color="#1a1a0a"),
                    dict(range=[1.2, 2.5], color="#0a1a0a"),
                ],
                threshold=dict(
                    line=dict(color="white", width=2),
                    thickness=0.75,
                    value=pcr_value,
                ),
            ),
            title=dict(text="PCR (ATM±2)", font=dict(size=14)),
        ))
        fig.update_layout(
            **LAYOUT_DEFAULTS,
            height=250,
            margin=dict(t=50, b=10, l=20, r=20),
        )
        return fig

    # ── 3. PCR multi-version line chart ──────────────────────────────────

    def build_pcr_multi_chart(self, df: pd.DataFrame) -> go.Figure:
        x = df.get("timestamp", pd.RangeIndex(len(df)))
        fig = go.Figure()

        configs = [
            ("pcr_atm0", "ATM Only", PURPLE),
            ("pcr_atm1", "ATM ±1", TEAL),
            ("pcr_atm2", "ATM ±2", BLUE),
        ]
        for col, name, color in configs:
            if col in df.columns:
                fig.add_trace(go.Scatter(
                    x=x, y=df[col], name=name,
                    line=dict(color=color, width=2),
                ))

        # Reference lines
        for val, color, label in [(1.2, GREEN, "Bullish"), (0.8, RED, "Bearish"), (1.0, GREY, "Neutral")]:
            fig.add_hline(
                y=val, line_dash="dot", line_color=color,
                annotation_text=label, annotation_position="right",
                annotation_font_color=color, opacity=0.6,
            )

        fig.update_layout(
            **LAYOUT_DEFAULTS,
            height=380,
            title="PCR — Three Versions",
            yaxis_title="PCR",
            hovermode="x unified",
            margin=dict(t=40, b=30, l=50, r=20),
        )
        return fig

    # ── 4. OI bar chart ───────────────────────────────────────────────────

    def build_oi_bar_chart(self, snapshot: dict) -> go.Figure:
        chain = snapshot.get("chain", {})
        if not chain:
            return go.Figure()

        rows = sorted(chain.values(), key=lambda r: r["strike"])
        strikes = [str(r["strike"]) for r in rows]
        put_coi = [r.get("put_coi", 0) for r in rows]
        call_coi = [-abs(r.get("call_coi", 0)) for r in rows]  # negative for visual

        fig = go.Figure()
        fig.add_trace(go.Bar(
            x=strikes, y=put_coi, name="Put COI",
            marker_color=GREEN, opacity=0.8,
        ))
        fig.add_trace(go.Bar(
            x=strikes, y=call_coi, name="Call COI",
            marker_color=RED, opacity=0.8,
        ))

        atm = snapshot.get("atm_strike")
        if atm:
            fig.add_vline(
                x=str(atm), line_dash="dash", line_color=YELLOW,
                annotation_text="ATM", annotation_font_color=YELLOW,
            )

        fig.update_layout(
            **LAYOUT_DEFAULTS,
            height=320,
            title="Change in OI by Strike (Put +ve / Call -ve)",
            barmode="overlay",
            margin=dict(t=40, b=30, l=50, r=20),
            xaxis_title="Strike",
            yaxis_title="Change in OI",
        )
        return fig

    # ── 5. PCR trend chart ────────────────────────────────────────────────

    def build_pcr_trend(self, df: pd.DataFrame) -> go.Figure:
        if "pcr_atm2" not in df.columns or df.empty:
            return go.Figure()

        x = df.get("timestamp", pd.RangeIndex(len(df)))
        pcr = df["pcr_atm2"].dropna()

        # Rolling 5-period MA for trend
        ma5 = pcr.rolling(5).mean()

        fig = go.Figure()
        fig.add_trace(go.Scatter(x=x, y=pcr, name="PCR", line=dict(color=BLUE, width=1.5)))
        fig.add_trace(go.Scatter(x=x, y=ma5, name="5-min MA", line=dict(color=ORANGE, width=2, dash="dot")))

        fig.add_hrect(y0=1.2, y1=2.5, fillcolor=GREEN, opacity=0.05, line_width=0)
        fig.add_hrect(y0=0, y1=0.8, fillcolor=RED, opacity=0.05, line_width=0)

        fig.update_layout(
            **LAYOUT_DEFAULTS,
            height=280,
            title="PCR Trend (ATM±2)",
            yaxis_title="PCR",
            margin=dict(t=40, b=30, l=50, r=20),
        )
        return fig

    # ── 6. OI timeline heatmap ────────────────────────────────────────────

    def build_oi_timeline_heatmap(self, timeline_df: pd.DataFrame) -> go.Figure:
        """
        Heatmap: strikes (y-axis) vs time (x-axis), colour = put_coi – call_coi.
        Positive = put heavy (bullish support), negative = call heavy (bearish resistance).
        """
        if timeline_df.empty:
            return go.Figure()

        fig = go.Figure(go.Heatmap(
            z=timeline_df.values,
            x=timeline_df.columns.tolist(),
            y=timeline_df.index.tolist(),
            colorscale=[
                [0.0, RED],
                [0.5, "#161b22"],
                [1.0, GREEN],
            ],
            zmid=0,
            colorbar=dict(title="Put−Call COI", tickfont=dict(color="#e6edf3")),
        ))
        fig.update_layout(
            **LAYOUT_DEFAULTS,
            height=450,
            title="OI Imbalance Timeline (Strike × Time)",
            xaxis_title="Time",
            yaxis_title="Strike",
        )
        return fig

    # ── 7. Equity curve ───────────────────────────────────────────────────

    def build_equity_curve(self, trades_df: pd.DataFrame) -> go.Figure:
        if trades_df.empty or "pnl" not in trades_df.columns:
            return go.Figure()

        equity = trades_df["pnl"].cumsum()
        colors = [GREEN if v >= 0 else RED for v in trades_df["pnl"]]

        fig = make_subplots(rows=2, cols=1, shared_xaxes=True, row_heights=[0.7, 0.3])

        fig.add_trace(go.Scatter(
            x=trades_df.index, y=equity, name="Equity Curve",
            fill="tozeroy", fillcolor="rgba(63,185,80,0.1)",
            line=dict(color=GREEN, width=2),
        ), row=1, col=1)

        fig.add_trace(go.Bar(
            x=trades_df.index, y=trades_df["pnl"], name="Trade P&L",
            marker_color=colors,
        ), row=2, col=1)

        fig.update_layout(
            **LAYOUT_DEFAULTS,
            height=400,
            title="Backtest Equity Curve",
            margin=dict(t=40, b=30, l=50, r=20),
        )
        return fig

"""
ui/oi_timeline.py — OI Timeline heatmap visualization.

Shows how institutional positioning (COI) evolves across strikes over time.
This is the 'visual OI timeline' feature that lets you see the buildup pattern
instead of reading raw numbers.
"""
from __future__ import annotations
import streamlit as st
import pandas as pd
import plotly.graph_objects as go

from core.config import Config
from db.database import Database


def render_oi_timeline(db: Database, cfg: Config) -> None:
    st.subheader("📊 OI Timeline — Institutional Positioning")
    st.caption(
        "Heatmap of Put COI − Call COI by strike over time. "
        "Green = put buildup (support/bullish). Red = call buildup (resistance/bearish)."
    )

    # Fetch OI snapshots
    snapshots = _get_oi_snapshot_series(db, cfg)

    if not snapshots:
        st.info("No OI snapshot data yet. Start the live feed to populate the timeline.")
        _render_explanation()
        return

    # Build heatmap dataframe
    timeline_df = _build_timeline_df(snapshots)
    if timeline_df.empty:
        st.warning("Could not build timeline from available snapshots.")
        return

    # Heatmap
    fig = _build_heatmap(timeline_df)
    st.plotly_chart(fig, width='stretch')

    # Dominant strikes table
    st.subheader("Dominant Strikes (Highest COI Activity)")
    _render_dominant_strikes(snapshots)

    # Net flow over time
    st.subheader("Cumulative Net OI Flow (Session)")
    _render_net_flow_chart(db)


def _get_oi_snapshot_series(db: Database, cfg: Config) -> list[dict]:
    """Load OI snapshots from DB and return a sorted list."""
    snaps = []
    try:
        for _ in range(1):   # Get latest snapshot
            snap = db.get_latest_oi_snapshot()
            if snap:
                snaps.append(snap)
    except Exception:
        pass
    return snaps


def _build_timeline_df(snapshots: list[dict]) -> pd.DataFrame:
    """
    Build a pivot: rows = strikes, columns = timestamps.
    Values = put_coi - call_coi at each strike×time.
    """
    rows = []
    for snap in snapshots:
        ts = snap.get("timestamp", "")
        chain = snap.get("chain", {})
        for strike_str, row in chain.items():
            try:
                strike = int(strike_str)
                net = float(row.get("put_coi", 0) or 0) - float(row.get("call_coi", 0) or 0)
                rows.append({"timestamp": ts, "strike": strike, "net_coi": net})
            except (ValueError, TypeError):
                continue

    if not rows:
        return pd.DataFrame()

    df = pd.DataFrame(rows)
    pivot = df.pivot_table(index="strike", columns="timestamp", values="net_coi", aggfunc="sum")
    pivot = pivot.sort_index(ascending=False)
    return pivot


def _build_heatmap(timeline_df: pd.DataFrame) -> go.Figure:
    BG = "#0d1117"
    CARD = "#161b22"
    GREEN = "#3fb950"
    RED = "#f85149"

    fig = go.Figure(go.Heatmap(
        z=timeline_df.values,
        x=timeline_df.columns.tolist(),
        y=[str(s) for s in timeline_df.index.tolist()],
        colorscale=[
            [0.0, RED],
            [0.5, "#161b22"],
            [1.0, GREEN],
        ],
        zmid=0,
        colorbar=dict(
            title="Put−Call COI",
            tickfont=dict(color="#e6edf3"),
            titlefont=dict(color="#e6edf3"),
        ),
        hovertemplate=(
            "Strike: %{y}<br>"
            "Time: %{x}<br>"
            "Net COI: %{z:,.0f}<extra></extra>"
        ),
    ))

    fig.update_layout(
        template="plotly_dark",
        paper_bgcolor=CARD,
        plot_bgcolor=BG,
        font=dict(color="#e6edf3", family="monospace"),
        height=500,
        title="OI Imbalance Heatmap (Strike × Time)",
        xaxis_title="Time",
        yaxis_title="Strike",
        margin=dict(t=50, b=40, l=70, r=20),
    )
    return fig


def _render_dominant_strikes(snapshots: list[dict]) -> None:
    if not snapshots:
        return

    snap = snapshots[-1]
    chain = snap.get("chain", {})
    rows = []

    for strike_str, row in chain.items():
        try:
            strike = int(strike_str)
            put_coi = float(row.get("put_coi", 0) or 0)
            call_coi = float(row.get("call_coi", 0) or 0)
            total = abs(put_coi) + abs(call_coi)
            rows.append({
                "Strike": strike,
                "Put COI": f"{put_coi:,.0f}",
                "Call COI": f"{call_coi:,.0f}",
                "Net": f"{put_coi - call_coi:+,.0f}",
                "Total Activity": total,
                "Dominant": "PUT ▲" if put_coi > call_coi else "CALL ▼",
            })
        except (ValueError, TypeError):
            continue

    if rows:
        df = pd.DataFrame(rows).sort_values("Total Activity", ascending=False).head(10)
        df = df.drop(columns=["Total Activity"])
        st.dataframe(df, width='stretch', hide_index=True)


def _render_net_flow_chart(db: Database) -> None:
    analytics = db.get_oi_analytics(limit=200)
    if not analytics:
        return

    df = pd.DataFrame(analytics)
    if "net_flow_cumulative" not in df.columns:
        return

    import plotly.graph_objects as go
    CARD = "#161b22"
    BG = "#0d1117"
    GREEN = "#3fb950"
    RED = "#f85149"
    BORDER = "#30363d"

    colors = [GREEN if v >= 0 else RED for v in df["net_flow_cumulative"]]

    fig = go.Figure(go.Bar(
        x=df.get("timestamp", df.index),
        y=df["net_flow_cumulative"],
        marker_color=colors,
        name="Cumulative Net OI Flow",
    ))

    fig.add_scatter(
        x=df.get("timestamp", df.index),
        y=df["net_flow_cumulative"],
        mode="lines", name="Trend",
        line=dict(color="#58a6ff", width=2),
    )

    fig.update_layout(
        template="plotly_dark",
        paper_bgcolor=CARD, plot_bgcolor=BG,
        font=dict(color="#e6edf3"),
        height=280,
        title="Cumulative Net OI Flow (Session)",
        xaxis=dict(gridcolor=BORDER),
        yaxis=dict(gridcolor=BORDER, title="Net Flow"),
        margin=dict(t=40, b=30, l=50, r=20),
    )
    st.plotly_chart(fig, width='stretch')


def _render_explanation() -> None:
    st.markdown("""
**How to read the OI Timeline:**

The heatmap shows how institutional traders build positions throughout the day.

- **Green cells** (put buildup) at a strike → Market makers writing puts → expect that level to act as support
- **Red cells** (call buildup) at a strike → Market makers writing calls → expect that level to act as resistance
- **Intensity** = strength of positioning
- The ATM strike area typically shows the most activity

**Watching the timeline evolve gives you a real-time picture of where institutions
are placing their bets — far more useful than a single PCR number.**
""")

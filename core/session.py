"""
core/session.py — Lightweight session-state helpers.
Provides typed getters/setters that wrap st.session_state.
"""
from __future__ import annotations
import datetime
from typing import Any, Optional


class SessionState:
    """
    Thin wrapper around st.session_state so other modules can import
    this class instead of hard-coding key strings.
    """

    @staticmethod
    def get(key: str, default: Any = None) -> Any:
        import streamlit as st
        return st.session_state.get(key, default)

    @staticmethod
    def set(key: str, value: Any) -> None:
        import streamlit as st
        st.session_state[key] = value

    # ── Typed helpers ────────────────────────────────────────────────────

    @staticmethod
    def is_running() -> bool:
        return SessionState.get("running", False)

    @staticmethod
    def is_replay() -> bool:
        return SessionState.get("replay_mode", False)

    @staticmethod
    def atm_strike() -> Optional[int]:
        return SessionState.get("atm_strike")

    @staticmethod
    def atm_lock_time() -> Optional[datetime.datetime]:
        return SessionState.get("atm_lock_time")

    @staticmethod
    def lock_atm(strike: int) -> None:
        SessionState.set("atm_strike", strike)
        SessionState.set("atm_locked", True)
        SessionState.set("atm_lock_time", datetime.datetime.now())

    @staticmethod
    def push_history(row: dict) -> None:
        import streamlit as st
        history: list = st.session_state.get("history", [])
        history.append(row)
        # keep bounded
        max_rows: int = st.session_state.get("config").max_history_rows if st.session_state.get("config") else 400
        if len(history) > max_rows:
            history = history[-max_rows:]
        st.session_state["history"] = history

    @staticmethod
    def push_signal(signal: dict) -> None:
        import streamlit as st
        signals: list = st.session_state.get("signals", [])
        signals.append(signal)
        st.session_state["signals"] = signals[-100:]

    @staticmethod
    def clear_day() -> None:
        """Reset intraday state at market open."""
        keys = ["atm_locked", "atm_strike", "atm_lock_time", "history", "signals"]
        import streamlit as st
        for k in keys:
            if k in ("atm_locked",):
                st.session_state[k] = False
            elif k in ("atm_strike", "atm_lock_time"):
                st.session_state[k] = None
            else:
                st.session_state[k] = []

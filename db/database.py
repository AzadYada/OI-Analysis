"""
db/database.py — SQLite persistence layer.

Tables:
  pcr_history      : PCR snapshots (all three versions) per minute
  oi_snapshots     : Full option chain OI snapshots (compressed)
  signals          : Generated trade signals
  trades           : Backtest / live trade log
  spot_vwap        : Spot price + VWAP per minute
  oi_analytics     : OI momentum/imbalance analytics per minute
"""
from __future__ import annotations
import json
import sqlite3
from contextlib import contextmanager
from typing import Any, Optional

from utils.logger import get_logger

logger = get_logger(__name__)

DDL = """
CREATE TABLE IF NOT EXISTS pcr_history (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    timestamp       TEXT NOT NULL,
    trade_date      TEXT NOT NULL,
    atm_strike      INTEGER,
    spot_price      REAL,
    pcr_atm0        REAL,
    pcr_atm1        REAL,
    pcr_atm2        REAL,
    put_coi_atm2    REAL,
    call_coi_atm2   REAL,
    oi_imbalance    REAL,
    net_oi_flow     REAL,
    bias            TEXT,
    confirmation_score INTEGER
);

CREATE TABLE IF NOT EXISTS oi_snapshots (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    timestamp       TEXT NOT NULL,
    trade_date      TEXT NOT NULL,
    atm_strike      INTEGER,
    spot_price      REAL,
    chain_json      TEXT        -- compressed option chain JSON
);

CREATE TABLE IF NOT EXISTS signals (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    timestamp       TEXT NOT NULL,
    trade_date      TEXT NOT NULL,
    signal          TEXT,
    bias            TEXT,
    pcr_atm2        REAL,
    spot_price      REAL,
    vwap            REAL,
    confirmation_score INTEGER,
    reasons         TEXT,
    stop_loss_ref   REAL,
    entry_price     REAL
);

CREATE TABLE IF NOT EXISTS spot_vwap (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    timestamp   TEXT NOT NULL,
    trade_date  TEXT NOT NULL,
    spot        REAL,
    vwap        REAL,
    vwap_u1     REAL,
    vwap_l1     REAL,
    volume      REAL
);

CREATE TABLE IF NOT EXISTS oi_analytics (
    id                   INTEGER PRIMARY KEY AUTOINCREMENT,
    timestamp            TEXT NOT NULL,
    trade_date           TEXT NOT NULL,
    oi_imbalance         REAL,
    net_oi_flow          REAL,
    volume_ratio         REAL,
    put_coi_momentum     REAL,
    call_coi_momentum    REAL,
    net_flow_cumulative  REAL,
    oi_velocity          REAL,
    oi_bias              TEXT,
    strength             TEXT
);

CREATE TABLE IF NOT EXISTS trades (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    trade_date      TEXT NOT NULL,
    entry_time      TEXT,
    exit_time       TEXT,
    signal          TEXT,
    atm_strike      INTEGER,
    entry_price     REAL,
    exit_price      REAL,
    stop_loss       REAL,
    pnl             REAL,
    pnl_pct         REAL,
    result          TEXT,
    notes           TEXT
);

CREATE INDEX IF NOT EXISTS idx_pcr_date ON pcr_history(trade_date);
CREATE INDEX IF NOT EXISTS idx_signals_date ON signals(trade_date);
CREATE INDEX IF NOT EXISTS idx_spot_date ON spot_vwap(trade_date);
"""


class Database:
    """Thread-safe SQLite wrapper with typed insert/query methods."""

    def __init__(self, db_path: str = "pcr_vwap.db") -> None:
        self.db_path = db_path
        self._init_db()

    # ── Init ─────────────────────────────────────────────────────────────

    def _init_db(self) -> None:
        with self._conn() as conn:
            conn.executescript(DDL)
        logger.info("Database initialised: %s", self.db_path)

    @contextmanager
    def _conn(self):
        conn = sqlite3.connect(self.db_path, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    # ── PCR History ───────────────────────────────────────────────────────

    def insert_pcr(self, row: dict) -> None:
        sql = """
        INSERT INTO pcr_history
            (timestamp, trade_date, atm_strike, spot_price,
             pcr_atm0, pcr_atm1, pcr_atm2,
             put_coi_atm2, call_coi_atm2,
             oi_imbalance, net_oi_flow, bias, confirmation_score)
        VALUES
            (:timestamp, :trade_date, :atm_strike, :spot_price,
             :pcr_atm0, :pcr_atm1, :pcr_atm2,
             :put_coi_atm2, :call_coi_atm2,
             :oi_imbalance, :net_oi_flow, :bias, :confirmation_score)
        """
        with self._conn() as conn:
            conn.execute(sql, row)

    def get_pcr_history(self, trade_date: str = "", limit: int = 200) -> list[dict]:
        if trade_date:
            sql = "SELECT * FROM pcr_history WHERE trade_date=? ORDER BY id DESC LIMIT ?"
            args = (trade_date, limit)
        else:
            sql = "SELECT * FROM pcr_history ORDER BY id DESC LIMIT ?"
            args = (limit,)
        with self._conn() as conn:
            rows = conn.execute(sql, args).fetchall()
        return [dict(r) for r in reversed(rows)]

    # ── OI Snapshots ──────────────────────────────────────────────────────

    def insert_oi_snapshot(self, timestamp: str, trade_date: str,
                           atm_strike: int, spot_price: float,
                           chain: dict) -> None:
        chain_json = json.dumps(
            {str(k): v for k, v in chain.items()},
            separators=(",", ":"),
        )
        sql = """
        INSERT INTO oi_snapshots (timestamp, trade_date, atm_strike, spot_price, chain_json)
        VALUES (?, ?, ?, ?, ?)
        """
        with self._conn() as conn:
            conn.execute(sql, (timestamp, trade_date, atm_strike, spot_price, chain_json))

    def get_latest_oi_snapshot(self) -> Optional[dict]:
        sql = "SELECT * FROM oi_snapshots ORDER BY id DESC LIMIT 1"
        with self._conn() as conn:
            row = conn.execute(sql).fetchone()
        if row is None:
            return None
        d = dict(row)
        d["chain"] = json.loads(d["chain_json"])
        return d

    # ── Signals ───────────────────────────────────────────────────────────

    def insert_signal(self, row: dict) -> None:
        sql = """
        INSERT INTO signals
            (timestamp, trade_date, signal, bias, pcr_atm2, spot_price,
             vwap, confirmation_score, reasons, stop_loss_ref, entry_price)
        VALUES
            (:timestamp, :trade_date, :signal, :bias, :pcr_atm2, :spot_price,
             :vwap, :confirmation_score, :reasons, :stop_loss_ref, :entry_price)
        """
        with self._conn() as conn:
            conn.execute(sql, row)

    def get_signals(self, trade_date: str = "", limit: int = 50) -> list[dict]:
        if trade_date:
            sql = "SELECT * FROM signals WHERE trade_date=? ORDER BY id DESC LIMIT ?"
            args = (trade_date, limit)
        else:
            sql = "SELECT * FROM signals ORDER BY id DESC LIMIT ?"
            args = (limit,)
        with self._conn() as conn:
            rows = conn.execute(sql, args).fetchall()
        return [dict(r) for r in reversed(rows)]

    # ── Spot / VWAP ───────────────────────────────────────────────────────

    def insert_spot_vwap(self, row: dict) -> None:
        sql = """
        INSERT INTO spot_vwap (timestamp, trade_date, spot, vwap, vwap_u1, vwap_l1, volume)
        VALUES (:timestamp, :trade_date, :spot, :vwap, :vwap_u1, :vwap_l1, :volume)
        """
        with self._conn() as conn:
            conn.execute(sql, row)

    def get_spot_vwap(self, trade_date: str = "", limit: int = 400) -> list[dict]:
        if trade_date:
            sql = "SELECT * FROM spot_vwap WHERE trade_date=? ORDER BY id ASC LIMIT ?"
            args = (trade_date, limit)
        else:
            sql = "SELECT * FROM spot_vwap ORDER BY id DESC LIMIT ?"
            args = (limit,)
        with self._conn() as conn:
            rows = conn.execute(sql, args).fetchall()
        return [dict(r) for r in rows]

    # ── OI Analytics ──────────────────────────────────────────────────────

    def insert_oi_analytics(self, row: dict) -> None:
        sql = """
        INSERT INTO oi_analytics
            (timestamp, trade_date, oi_imbalance, net_oi_flow, volume_ratio,
             put_coi_momentum, call_coi_momentum, net_flow_cumulative,
             oi_velocity, oi_bias, strength)
        VALUES
            (:timestamp, :trade_date, :oi_imbalance, :net_oi_flow, :volume_ratio,
             :put_coi_momentum, :call_coi_momentum, :net_flow_cumulative,
             :oi_velocity, :oi_bias, :strength)
        """
        with self._conn() as conn:
            conn.execute(sql, row)

    def get_oi_analytics(self, trade_date: str = "", limit: int = 200) -> list[dict]:
        if trade_date:
            sql = "SELECT * FROM oi_analytics WHERE trade_date=? ORDER BY id ASC LIMIT ?"
            args = (trade_date, limit)
        else:
            sql = "SELECT * FROM oi_analytics ORDER BY id DESC LIMIT ?"
            args = (limit,)
        with self._conn() as conn:
            rows = conn.execute(sql, args).fetchall()
        return [dict(r) for r in rows]

    # ── Trades ────────────────────────────────────────────────────────────

    def insert_trade(self, row: dict) -> None:
        sql = """
        INSERT INTO trades
            (trade_date, entry_time, exit_time, signal, atm_strike,
             entry_price, exit_price, stop_loss, pnl, pnl_pct, result, notes)
        VALUES
            (:trade_date, :entry_time, :exit_time, :signal, :atm_strike,
             :entry_price, :exit_price, :stop_loss, :pnl, :pnl_pct, :result, :notes)
        """
        with self._conn() as conn:
            conn.execute(sql, row)

    def get_trades(self, trade_date: str = "", limit: int = 200) -> list[dict]:
        if trade_date:
            sql = "SELECT * FROM trades WHERE trade_date=? ORDER BY id DESC LIMIT ?"
            args = (trade_date, limit)
        else:
            sql = "SELECT * FROM trades ORDER BY id DESC LIMIT ?"
            args = (limit,)
        with self._conn() as conn:
            rows = conn.execute(sql, args).fetchall()
        return [dict(r) for r in rows]

    # ── Generic latest snapshot ───────────────────────────────────────────

    def get_latest_snapshot(self) -> Optional[dict]:
        """Return the most recent combined metrics row."""
        pcr_rows = self.get_pcr_history(limit=1)
        sv_rows = self.get_spot_vwap(limit=1)
        sig_rows = self.get_signals(limit=1)

        if not pcr_rows:
            return None

        result = dict(pcr_rows[-1])
        if sv_rows:
            sv = sv_rows[-1]
            result["vwap"] = sv.get("vwap")
            result["spot_price"] = sv.get("spot")
        if sig_rows:
            result["signal"] = sig_rows[-1].get("signal")

        result["atm_strike"] = result.get("atm_strike")
        result["spot_change"] = None  # could compute from history
        return result

    # ── Utilities ────────────────────────────────────────────────────────

    def clear_day(self, trade_date: str) -> None:
        """Clear all data for a given trade date (for replay reset)."""
        tables = ["pcr_history", "oi_snapshots", "signals", "spot_vwap", "oi_analytics"]
        with self._conn() as conn:
            for t in tables:
                conn.execute(f"DELETE FROM {t} WHERE trade_date=?", (trade_date,))
        logger.info("Cleared data for %s", trade_date)

    def get_available_dates(self) -> list[str]:
        sql = "SELECT DISTINCT trade_date FROM spot_vwap ORDER BY trade_date DESC"
        with self._conn() as conn:
            rows = conn.execute(sql).fetchall()
        return [r["trade_date"] for r in rows]

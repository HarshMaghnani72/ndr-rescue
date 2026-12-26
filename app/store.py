"""SQLite persistence: conversations, messages, per-shipment timeline, write-back outbox, opt-outs."""
from __future__ import annotations

import json
import os
import sqlite3
import threading
import time
import uuid
from typing import Any, Iterable

SCHEMA = """
CREATE TABLE IF NOT EXISTS conversations (
  id TEXT PRIMARY KEY, awb TEXT NOT NULL, ndr_id TEXT, brand TEXT, reason TEXT, customer_name TEXT, phone TEXT,
  city TEXT, orig_line1 TEXT, orig_pincode TEXT, item TEXT, cod_amount REAL, payment_mode TEXT,
  language TEXT, state TEXT, status TEXT, mode TEXT DEFAULT 'bot', human_agent TEXT,
  slots TEXT DEFAULT '{}', pending TEXT, reminder_sent INTEGER DEFAULT 0, off_topic INTEGER DEFAULT 0,
  outcome TEXT, outcome_detail TEXT, rescued INTEGER DEFAULT 0, needs_ops INTEGER DEFAULT 0, ops_note TEXT,
  tms_key TEXT, tenant TEXT, channel TEXT DEFAULT 'web', ndr_attempted_at REAL,
  created_at REAL, first_contact_at REAL, last_inbound_at REAL, last_outbound_at REAL, resolved_at REAL,
  msgs_out INTEGER DEFAULT 0, llm_in_tokens INTEGER DEFAULT 0, llm_out_tokens INTEGER DEFAULT 0,
  rw_in_tokens INTEGER DEFAULT 0, rw_out_tokens INTEGER DEFAULT 0
);
CREATE INDEX IF NOT EXISTS ix_conv_awb ON conversations(awb);
CREATE INDEX IF NOT EXISTS ix_conv_status ON conversations(status);
CREATE TABLE IF NOT EXISTS messages (
  id INTEGER PRIMARY KEY AUTOINCREMENT, conv_id TEXT, ts REAL, direction TEXT, sender TEXT, text TEXT
);
CREATE INDEX IF NOT EXISTS ix_msg_conv ON messages(conv_id, id);
CREATE TABLE IF NOT EXISTS timeline (
  id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL, awb TEXT, conv_id TEXT, type TEXT, detail TEXT
);
CREATE INDEX IF NOT EXISTS ix_tl_awb ON timeline(awb, id);
CREATE TABLE IF NOT EXISTS writebacks (
  idem_key TEXT PRIMARY KEY, conv_id TEXT, awb TEXT, action TEXT, payload TEXT, status TEXT,
  attempts INTEGER DEFAULT 0, response TEXT, last_error TEXT, created_at REAL, updated_at REAL
);
CREATE TABLE IF NOT EXISTS optouts (phone_hash TEXT PRIMARY KEY, awb TEXT, ts REAL);
CREATE TABLE IF NOT EXISTS ndr_seen (tenant TEXT, ndr_id TEXT, awb TEXT, ts REAL, PRIMARY KEY (tenant, ndr_id));
CREATE TABLE IF NOT EXISTS channel_events (provider TEXT, event_id TEXT, ts REAL, PRIMARY KEY (provider, event_id));
CREATE TABLE IF NOT EXISTS channel_sends (provider TEXT, message_id INTEGER, external_id TEXT, created_at REAL,
  PRIMARY KEY (provider, message_id));
"""

JSON_COLS = {"slots", "pending"}


class Store:
    def __init__(self, path: str = ":memory:"):
        if path != ":memory:" and os.path.dirname(path):
            os.makedirs(os.path.dirname(path), exist_ok=True)
        self.db = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
        self.db.row_factory = sqlite3.Row
        self.lock = threading.RLock()
        with self.lock:
            if path != ":memory:":
                self.db.execute("PRAGMA journal_mode=WAL")
            self.db.executescript(SCHEMA)
            self._ensure_column("conversations", "voice_call_attempted", "INTEGER DEFAULT 0")
            self._ensure_column("conversations", "voice_call_sid", "TEXT")

    def _ensure_column(self, table: str, column: str, definition: str) -> None:
        columns = {r[1] for r in self.db.execute(f"PRAGMA table_info({table})").fetchall()}
        if column not in columns:
            self.db.execute(f"ALTER TABLE {table} ADD COLUMN {column} {definition}")

    # ---------- generic ----------
    def _q(self, sql: str, args: Iterable = ()) -> list[sqlite3.Row]:
        with self.lock:
            return self.db.execute(sql, tuple(args)).fetchall()

    def _x(self, sql: str, args: Iterable = ()) -> None:
        with self.lock:
            self.db.execute(sql, tuple(args))

    @staticmethod
    def _conv(row: sqlite3.Row | None) -> dict | None:
        if row is None:
            return None
        d = dict(row)
        for c in JSON_COLS:
            d[c] = json.loads(d[c]) if d.get(c) else ({} if c == "slots" else None)
        return d

    # ---------- conversations ----------
    def create_conversation(self, **f: Any) -> dict:
        cid = f.pop("id", None) or "C" + uuid.uuid4().hex[:10].upper()
        f.setdefault("created_at", time.time())
        f.setdefault("state", "awaiting_reply")
        f.setdefault("status", "open")
        cols = ["id"] + list(f)
        vals = [cid] + [json.dumps(v) if k in JSON_COLS else v for k, v in f.items()]
        self._x(f"INSERT INTO conversations ({','.join(cols)}) VALUES ({','.join('?' * len(cols))})", vals)
        return self.get_conversation(cid)  # type: ignore[return-value]

    def get_conversation(self, cid: str) -> dict | None:
        rows = self._q("SELECT * FROM conversations WHERE id=?", [cid])
        return self._conv(rows[0]) if rows else None

    def update_conversation(self, cid: str, **f: Any) -> None:
        if not f:
            return
        sets = ",".join(f"{k}=?" for k in f)
        vals = [json.dumps(v) if k in JSON_COLS else v for k, v in f.items()]
        self._x(f"UPDATE conversations SET {sets} WHERE id=?", vals + [cid])

    def add_tokens(self, cid: str, tin: int, tout: int) -> None:
        self._x("UPDATE conversations SET llm_in_tokens=llm_in_tokens+?, llm_out_tokens=llm_out_tokens+? WHERE id=?", [tin, tout, cid])

    def add_rw_tokens(self, cid: str, tin: int, tout: int) -> None:
        self._x("UPDATE conversations SET rw_in_tokens=rw_in_tokens+?, rw_out_tokens=rw_out_tokens+? WHERE id=?", [tin, tout, cid])

    def conversation_for_awb(self, awb: str, tenant: str | None = None) -> dict | None:
        sql, args = "SELECT * FROM conversations WHERE awb=?", [awb]
        if tenant:
            sql += " AND tenant=?"
            args.append(tenant)
        rows = self._q(sql + " ORDER BY created_at DESC LIMIT 1", args)
        return self._conv(rows[0]) if rows else None

    def conversation_for_ndr(self, tenant: str, ndr_id: str) -> dict | None:
        """Return the conversation created for one tenant/NDR event, if any.

        Webhooks and polling are intentionally both enabled.  This lookup makes
        conversation creation itself idempotent as a second line of defence,
        even if a caller bypasses the ``ndr_seen`` intake dedupe.
        """
        rows = self._q(
            "SELECT * FROM conversations WHERE tenant=? AND ndr_id=? "
            "ORDER BY created_at DESC LIMIT 1",
            [tenant, ndr_id],
        )
        return self._conv(rows[0]) if rows else None

    def list_conversations(self, status=None, reason=None, brand=None, language=None, q=None, mode=None,
                           needs_ops=None, limit=200) -> list[dict]:
        where, args = [], []
        for col, v in (("status", status), ("reason", reason), ("brand", brand), ("language", language), ("mode", mode)):
            if v:
                where.append(f"{col}=?")
                args.append(v)
        if needs_ops:
            where.append("needs_ops=1")
        if q:
            where.append("(awb LIKE ? OR customer_name LIKE ? OR id LIKE ?)")
            args += [f"%{q}%"] * 3
        sql = "SELECT * FROM conversations" + (" WHERE " + " AND ".join(where) if where else "") + " ORDER BY COALESCE(last_inbound_at, last_outbound_at, created_at) DESC LIMIT ?"
        return [self._conv(r) for r in self._q(sql, args + [limit])]  # type: ignore[misc]

    def all_conversations(self) -> list[dict]:
        return [self._conv(r) for r in self._q("SELECT * FROM conversations")]  # type: ignore[misc]

    def due_for_reminder(self, now: float, after_s: float) -> list[dict]:
        rows = self._q("""SELECT * FROM conversations WHERE status='open' AND mode='bot' AND reminder_sent=0
                          AND state IN ('awaiting_reply','collecting','confirming') AND last_outbound_at IS NOT NULL
                          AND last_outbound_at<=? AND (last_inbound_at IS NULL OR last_inbound_at<last_outbound_at)""", [now - after_s])
        return [self._conv(r) for r in rows]  # type: ignore[misc]

    def due_for_handoff(self, now: float, gap_s: float) -> list[dict]:
        rows = self._q("""SELECT * FROM conversations WHERE status='open' AND mode='bot' AND reminder_sent=1
                          AND last_outbound_at<=? AND (last_inbound_at IS NULL OR last_inbound_at<last_outbound_at)""", [now - gap_s])
        return [self._conv(r) for r in rows]  # type: ignore[misc]

    # ---------- messages ----------
    def add_message(self, cid: str, direction: str, sender: str, text: str) -> int:
        with self.lock:
            cur = self.db.execute("INSERT INTO messages (conv_id, ts, direction, sender, text) VALUES (?,?,?,?,?)",
                                  (cid, time.time(), direction, sender, text))
            return int(cur.lastrowid)

    def messages(self, cid: str, after_id: int = 0) -> list[dict]:
        return [dict(r) for r in self._q("SELECT * FROM messages WHERE conv_id=? AND id>? ORDER BY id", [cid, after_id])]

    def unsent_outbound(self, cid: str, provider: str) -> list[dict]:
        return [dict(r) for r in self._q(
            "SELECT m.* FROM messages m LEFT JOIN channel_sends s "
            "ON s.message_id=m.id AND s.provider=? "
            "WHERE m.conv_id=? AND m.direction='out' AND s.message_id IS NULL ORDER BY m.id",
            [provider, cid],
        )]

    def mark_channel_sent(self, provider: str, message_id: int, external_id: str = "") -> None:
        self._x("INSERT OR IGNORE INTO channel_sends (provider,message_id,external_id,created_at) VALUES (?,?,?,?)",
                [provider, message_id, external_id, time.time()])

    def claim_channel_event(self, provider: str, event_id: str) -> bool:
        with self.lock:
            cur = self.db.execute("INSERT OR IGNORE INTO channel_events (provider,event_id,ts) VALUES (?,?,?)",
                                  [provider, event_id, time.time()])
            return cur.rowcount == 1

    def conversation_for_phone(self, tenant: str, phone: str) -> dict | None:
        digits = "".join(ch for ch in (phone or "") if ch.isdigit())[-10:]
        if not digits:
            return None
        rows = self._q("SELECT * FROM conversations WHERE tenant=? AND phone LIKE ? "
                       "AND status IN ('open','needs_ops','no_reply') ORDER BY created_at DESC LIMIT 1",
                       [tenant, "%" + digits])
        return self._conv(rows[0]) if rows else None

    # ---------- timeline ----------
    def log(self, awb: str, conv_id: str | None, type_: str, detail: Any = None) -> None:
        self._x("INSERT INTO timeline (ts, awb, conv_id, type, detail) VALUES (?,?,?,?,?)",
                [time.time(), awb, conv_id, type_, json.dumps(detail, ensure_ascii=False, default=str) if detail is not None else None])

    def timeline(self, awb: str) -> list[dict]:
        out = []
        for r in self._q("SELECT * FROM timeline WHERE awb=? ORDER BY id", [awb]):
            d = dict(r)
            d["detail"] = json.loads(d["detail"]) if d["detail"] else None
            out.append(d)
        return out

    # ---------- write-backs (outbox) ----------
    def get_writeback(self, key: str) -> dict | None:
        rows = self._q("SELECT * FROM writebacks WHERE idem_key=?", [key])
        return dict(rows[0]) if rows else None

    def upsert_writeback(self, key: str, conv_id: str, awb: str, action: str, payload: dict) -> dict:
        now = time.time()
        self._x("""INSERT OR IGNORE INTO writebacks (idem_key, conv_id, awb, action, payload, status, created_at, updated_at)
                   VALUES (?,?,?,?,?,'pending',?,?)""", [key, conv_id, awb, action, json.dumps(payload, ensure_ascii=False), now, now])
        return self.get_writeback(key)  # type: ignore[return-value]

    def finish_writeback(self, key: str, status: str, response: Any = None, error: str | None = None, attempts_inc: int = 1) -> None:
        self._x("UPDATE writebacks SET status=?, response=?, last_error=?, attempts=attempts+?, updated_at=? WHERE idem_key=?",
                [status, json.dumps(response, default=str) if response is not None else None, error, attempts_inc, time.time(), key])

    def pending_writebacks(self) -> list[dict]:
        return [dict(r) for r in self._q("SELECT * FROM writebacks WHERE status='pending' ORDER BY created_at")]

    def writebacks_for(self, conv_id: str) -> list[dict]:
        return [dict(r) for r in self._q("SELECT * FROM writebacks WHERE conv_id=? ORDER BY created_at", [conv_id])]

    # ---------- opt-outs / seen ----------
    def add_optout(self, phone_hash: str, awb: str) -> None:
        self._x("INSERT OR IGNORE INTO optouts (phone_hash, awb, ts) VALUES (?,?,?)", [phone_hash, awb, time.time()])

    def is_opted_out(self, phone_hash: str) -> bool:
        return bool(self._q("SELECT 1 FROM optouts WHERE phone_hash=?", [phone_hash]))

    def mark_seen(self, tenant: str, ndr_id: str, awb: str) -> bool:
        """True if this NDR was new."""
        with self.lock:
            cur = self.db.execute("INSERT OR IGNORE INTO ndr_seen (tenant, ndr_id, awb, ts) VALUES (?,?,?,?)", (tenant, ndr_id, awb, time.time()))
            return cur.rowcount == 1

    def seen(self, tenant: str, ndr_id: str) -> bool:
        return bool(self._q("SELECT 1 FROM ndr_seen WHERE tenant=? AND ndr_id=?", [tenant, ndr_id]))

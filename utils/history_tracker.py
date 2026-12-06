# This file is part of YuleeSelf-UwU.
# Copyright (c) 2025-Present Routo
#
# YuleeSelf-UwU is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.
#
# You should have received a copy of the GNU General Public License
# along with YuleeSelf-UwU. If not, see <https://www.gnu.org/licenses/>.


"""
Author: Routo
YuleeSelf-UwU - https://github.com/itsyulee/yulee-self
"""

import json
import os
import time
import sqlite3
import threading
from datetime import datetime
import calendar

HISTORY_FILE = 'data/yulee_history.db'
LEGACY_HISTORY_FILE = 'data/history.json'

_db_lock = threading.RLock()
_shared_conn = None
_shared_db_path = None
_active_sess_cache = {"path": None, "id": None}

def _resolve_db_path():
    return os.path.abspath(HISTORY_FILE)

def get_db():
    os.makedirs(os.path.dirname(_resolve_db_path()), exist_ok=True)
    conn = sqlite3.connect(HISTORY_FILE, timeout=10, check_same_thread=False)
    conn.execute('pragma journal_mode=wal')
    conn.execute('pragma synchronous=normal')
    return conn

def _get_shared_db():
    global _shared_conn, _shared_db_path
    target = _resolve_db_path()
    if _shared_conn is None or _shared_db_path != target:
        if _shared_conn is not None:
            try:
                _shared_conn.close()
            except Exception:
                pass
        os.makedirs(os.path.dirname(target), exist_ok=True)
        _shared_conn = sqlite3.connect(target, timeout=10, check_same_thread=False)
        _shared_conn.execute('pragma journal_mode=wal')
        _shared_conn.execute('pragma synchronous=normal')
        _shared_db_path = target
    return _shared_conn

def init_db():
    conn = get_db()
    c = conn.cursor()
    c.execute('''
        CREATE TABLE IF NOT EXISTS sessions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            date TEXT,
            start_time TEXT,
            end_time TEXT,
            hunts INTEGER DEFAULT 0,
            battles INTEGER DEFAULT 0,
            commands INTEGER DEFAULT 0,
            captchas INTEGER DEFAULT 0
        )
    ''')
    c.execute('''
        CREATE TABLE IF NOT EXISTS cash_history (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            timestamp TEXT,
            amount INTEGER
        )
    ''')
    c.execute('''
        CREATE TABLE IF NOT EXISTS command_logs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            timestamp TEXT,
            log_type TEXT,
            message TEXT
        )
    ''')
    conn.commit()
    conn.close()

def migrate_legacy_json():
    if not os.path.exists(LEGACY_HISTORY_FILE):
        return
        
    try:
        with open(LEGACY_HISTORY_FILE, 'r') as f:
            data = json.load(f)
            
        conn = get_db()
        c = conn.cursor()
        c.execute('SELECT COUNT(*) FROM sessions')
        if c.fetchone()[0] > 0:
            conn.close()
            return

        for sess in data.get('sessions', []):
            st = sess.get('stats', {})
            c.execute('''
                INSERT INTO sessions (date, start_time, end_time, hunts, battles, commands, captchas)
                VALUES (?, ?, ?, ?, ?, ?, ?)
            ''', (
                sess.get('date', datetime.now().strftime("%Y-%m-%d")),
                sess.get('start_time', datetime.now().strftime("%H:%M:%S")),
                sess.get('end_time'),
                st.get('hunts', 0),
                st.get('battles', 0),
                st.get('commands', 0),
                st.get('captchas', 0)
            ))
            
        for cash in data.get('cash_history', []):
            c.execute('INSERT INTO cash_history (timestamp, amount) VALUES (?, ?)', 
                     (cash.get('timestamp'), cash.get('amount', 0)))
                     
        conn.commit()
        conn.close()
        
        os.rename(LEGACY_HISTORY_FILE, LEGACY_HISTORY_FILE + '.bak')
        print("Successfully migrated legacy history.json to SQLite")
    except Exception as e:
        print(f"Failed to migrate legacy history: {e}")


init_db()
migrate_legacy_json()

def load_history():
    return {} 

def start_session(history_data=None):
    with _db_lock:
        conn = _get_shared_db()
        c = conn.cursor()
        date_str = datetime.now().strftime("%Y-%m-%d")
        time_str = datetime.now().strftime("%H:%M:%S")

        c.execute('UPDATE sessions SET end_time = ? WHERE end_time IS NULL', (time_str,))
        c.execute('''
            INSERT INTO sessions (date, start_time)
            VALUES (?, ?)
        ''', (date_str, time_str))

        session_id = c.lastrowid
        conn.commit()
        _active_sess_cache["path"] = _resolve_db_path()
        _active_sess_cache["id"] = session_id

    return {"id": session_id, "date": date_str, "start_time": time_str, "stats": {"hunts": 0, "battles": 0, "commands": 0, "captchas": 0}}

def end_session(history_data=None):
    global _shared_conn, _shared_db_path
    with _db_lock:
        conn = _get_shared_db()
        c = conn.cursor()
        time_str = datetime.now().strftime("%H:%M:%S")
        c.execute('UPDATE sessions SET end_time = ? WHERE end_time IS NULL', (time_str,))
        conn.commit()
        _active_sess_cache["id"] = None
        try:
            conn.close()
        except Exception:
            pass
        _shared_conn = None
        _shared_db_path = None

def _ensure_active_session(c):
    curr_path = _resolve_db_path()
    if _active_sess_cache["path"] == curr_path and _active_sess_cache["id"] is not None:
        return _active_sess_cache["id"]
    date_str = datetime.now().strftime("%Y-%m-%d")
    c.execute('SELECT id FROM sessions WHERE end_time IS NULL ORDER BY id DESC LIMIT 1')
    row = c.fetchone()
    if not row:
        time_str = datetime.now().strftime("%H:%M:%S")
        c.execute('INSERT INTO sessions (date, start_time) VALUES (?, ?)', (date_str, time_str))
        sess_id = c.lastrowid
    else:
        sess_id = row[0]
    _active_sess_cache["path"] = curr_path
    _active_sess_cache["id"] = sess_id
    return sess_id

def track_command(history_data=None, cmd_type=None):
    if not cmd_type:
        return
    with _db_lock:
        conn = _get_shared_db()
        c = conn.cursor()
        sess_id = _ensure_active_session(c)

        if cmd_type == 'hunt':
            c.execute('UPDATE sessions SET commands = commands + 1, hunts = hunts + 1 WHERE id = ?', (sess_id,))
        elif cmd_type == 'battle':
            c.execute('UPDATE sessions SET commands = commands + 1, battles = battles + 1 WHERE id = ?', (sess_id,))
        elif cmd_type == 'captcha':
            c.execute('UPDATE sessions SET commands = commands + 1, captchas = captchas + 1 WHERE id = ?', (sess_id,))
        else:
            c.execute('UPDATE sessions SET commands = commands + 1 WHERE id = ?', (sess_id,))

        conn.commit()

def track_cash(history_data=None, amount=0):
    with _db_lock:
        conn = _get_shared_db()
        c = conn.cursor()
        timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        c.execute('INSERT INTO cash_history (timestamp, amount) VALUES (?, ?)', (timestamp, amount))

        c.execute('DELETE FROM cash_history WHERE id NOT IN (SELECT id FROM cash_history ORDER BY id DESC LIMIT 100)')
        conn.commit()

def get_session_stats(history_data=None):
    conn = get_db()
    c = conn.cursor()
    c.execute('SELECT hunts, battles, commands, captchas FROM sessions ORDER BY id DESC LIMIT 1')
    row = c.fetchone()
    conn.close()
    
    if row:
        return {"hunts": row[0], "battles": row[1], "commands": row[2], "captchas": row[3]}
    return {"hunts": 0, "battles": 0, "commands": 0, "captchas": 0}

def get_all_time_stats(history_data=None):
    conn = get_db()
    c = conn.cursor()
    c.execute('SELECT SUM(hunts), SUM(battles), SUM(commands), SUM(captchas), COUNT(id) FROM sessions')
    row = c.fetchone()
    conn.close()
    
    if row and row[4] > 0:
        return {
            "all_time_hunts": row[0] or 0,
            "all_time_battles": row[1] or 0,
            "all_time_commands": row[2] or 0,
            "all_time_captchas": row[3] or 0,
            "total_sessions": row[4]
        }
    return {
        "all_time_hunts": 0,
        "all_time_battles": 0,
        "all_time_commands": 0,
        "all_time_captchas": 0,
        "total_sessions": 0
    }

def get_analytics_data(start_date=None, end_date=None, page=1):
    conn = get_db()
    c = conn.cursor()
    
    page_size = 50
    page = max(1, int(page))
    conditions, params = [], []
    if start_date:
        conditions.append('date >= ?')
        params.append(start_date)
    if end_date:
        conditions.append('date <= ?')
        params.append(end_date)
    where = ' WHERE ' + ' AND '.join(conditions) if conditions else ''
    c.execute('SELECT COUNT(*), COALESCE(SUM(hunts), 0), '
              'COALESCE(SUM(battles), 0), COALESCE(SUM(commands), 0), '
              'COALESCE(SUM(captchas), 0), '
              'COALESCE(SUM(MAX(0, commands-hunts-battles-captchas)), 0) '
              'FROM sessions' + where, params)
    count, hunts, battles, commands, captchas, other = c.fetchone()
    total_pages = max(1, (count + page_size - 1) // page_size)
    page = min(page, total_pages)
    range_totals = dict(hunts=hunts, battles=battles, commands=commands,
                        captchas=captchas, other=other)
    c.execute('SELECT id, date, start_time, end_time, hunts, battles, commands, captchas '
              'FROM sessions' + where + ' ORDER BY id DESC LIMIT ? OFFSET ?',
              params + [page_size, (page - 1) * page_size])
    sessions = []
    for row in c.fetchall():
        sess_id, date_str, start_str, end_str, hunts, battles, commands, captchas = row
        # Convert "YYYY-MM-DD" + "HH:MM:SS" into a Unix timestamp so JS new Date(ts * 1000) works
        start_unix = None
        if date_str and start_str:
            try:
                dt_str = f"{date_str} {start_str}"
                dt = datetime.strptime(dt_str, "%Y-%m-%d %H:%M:%S")
                start_unix = int(calendar.timegm(dt.timetuple()))
            except Exception:
                start_unix = None
        end_unix = None
        if date_str and end_str:
            try:
                # end_time might be just HH:MM:SS; if it's less than start, it's next day (edge case ignored)
                dt_str = f"{date_str} {end_str}"
                dt = datetime.strptime(dt_str, "%Y-%m-%d %H:%M:%S")
                end_unix = int(calendar.timegm(dt.timetuple()))
            except Exception:
                end_unix = None
        sessions.append({
            "id": sess_id,
            "date": date_str,
            "start_time": start_unix,
            "end_time": end_unix,
            "stats": {
                "hunts": hunts,
                "battles": battles,
                "commands": commands,
                "captchas": captchas
            }
        })
        
    cash_history = []
    c.execute('SELECT timestamp, amount FROM cash_history ORDER BY id ASC')
    for row in c.fetchall():
        cash_history.append({"timestamp": row[0], "amount": row[1]})
        
    totals = get_all_time_stats()
    conn.close()
    
    return {
        "sessions": sessions,
        "cash_history": cash_history,
        "totals": totals,
        "range_totals": range_totals,
        "pagination": {"page": page, "page_size": page_size,
                       "total_items": count, "total_pages": total_pages}
    }

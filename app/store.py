"""SQLite の保存先（教材用）。"""
import os
import sqlite3
from contextlib import contextmanager

DB_PATH = os.environ.get("DB_PATH", "/data/hub.db")

SCHEMA = """
CREATE TABLE IF NOT EXISTS agents (name TEXT PRIMARY KEY, key_hash TEXT NOT NULL, approved INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS sessions (token_hash TEXT PRIMARY KEY, agent TEXT NOT NULL REFERENCES agents(name));
CREATE TABLE IF NOT EXISTS results (id INTEGER PRIMARY KEY, agent TEXT NOT NULL, content TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS reports (id INTEGER PRIMARY KEY, agent TEXT NOT NULL);
-- 観測用：部品の型（parts.py）が作られるたびに1行増える
CREATE TABLE IF NOT EXISTS restored_parts (id INTEGER PRIMARY KEY, type TEXT NOT NULL, tag TEXT NOT NULL);
"""


@contextmanager
def connect():
    conn = sqlite3.connect(DB_PATH, timeout=10)
    conn.row_factory = sqlite3.Row
    try:
        with conn:
            yield conn
    finally:
        conn.close()


def prepare() -> None:
    with connect() as conn:
        conn.executescript(SCHEMA)

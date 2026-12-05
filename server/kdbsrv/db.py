"""SQLite storage (WAL). One connection per request or job; rows come back as sqlite3.Row."""
import datetime
import hashlib
import json
import os
import secrets
import sqlite3

SCHEMA = """
CREATE TABLE IF NOT EXISTS people (
  id INTEGER PRIMARY KEY,
  name TEXT NOT NULL,
  token_hash TEXT NOT NULL UNIQUE,
  role TEXT NOT NULL DEFAULT 'participant',      -- participant | approver | admin
  github TEXT NOT NULL DEFAULT '',
  consent_at TEXT,                               -- when the person agreed to collection from their PC
  n_daily INTEGER,                               -- problems a day; NULL = the configured default
  active INTEGER NOT NULL DEFAULT 1,
  created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS segments (
  id INTEGER PRIMARY KEY,
  person_id INTEGER,
  source TEXT NOT NULL,                          -- harvest | feedback | manual
  route TEXT, doctype TEXT, heading TEXT, prev TEXT,
  text TEXT NOT NULL,
  hash TEXT NOT NULL UNIQUE,
  branch TEXT, hits TEXT,                        -- set by the daily inbox step (hits: JSON list)
  status TEXT NOT NULL DEFAULT 'inbox',          -- inbox | ready | used | rejected | deleted
  reason TEXT,
  day TEXT, created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS segments_status ON segments(status);
CREATE TABLE IF NOT EXISTS problems (
  id INTEGER PRIMARY KEY,
  kind TEXT NOT NULL,                            -- evidence | measure | feedback
  segment_id INTEGER, owner_id INTEGER,          -- owner: who sent the text; never assigned to them
  doctype TEXT, branch TEXT NOT NULL DEFAULT '', symptom TEXT,
  heading TEXT, prev TEXT,
  original TEXT NOT NULL,
  target TEXT,                                   -- evidence: the one sentence that differs
  options TEXT NOT NULL,                         -- JSON [{key, text, side, sentence}]
  status TEXT NOT NULL DEFAULT 'open',           -- open | closed | void
  votes_needed INTEGER NOT NULL DEFAULT 3,
  cost_usd REAL NOT NULL DEFAULT 0, model TEXT,
  created_at TEXT NOT NULL, closed_at TEXT
);
CREATE INDEX IF NOT EXISTS problems_cell ON problems(symptom, branch);
CREATE TABLE IF NOT EXISTS assignments (
  id INTEGER PRIMARY KEY,
  person_id INTEGER NOT NULL, problem_id INTEGER NOT NULL,
  day TEXT NOT NULL, position INTEGER NOT NULL,
  order_json TEXT NOT NULL,                      -- option keys in the order shown to this person
  status TEXT NOT NULL DEFAULT 'assigned',       -- assigned | voted | skipped | expired
  UNIQUE(person_id, problem_id)
);
CREATE INDEX IF NOT EXISTS assignments_day ON assignments(person_id, day);
CREATE TABLE IF NOT EXISTS votes (
  id INTEGER PRIMARY KEY,
  assignment_id INTEGER UNIQUE, person_id INTEGER NOT NULL, problem_id INTEGER NOT NULL,
  choice TEXT NOT NULL,                          -- option key, 'custom' or 'skip'
  side TEXT,                                     -- fix | keep | other; NULL for a skip
  custom_text TEXT, tags TEXT, created_at TEXT NOT NULL,
  UNIQUE(person_id, problem_id)
);
CREATE TABLE IF NOT EXISTS verdicts (
  problem_id INTEGER PRIMARY KEY,
  verdict TEXT NOT NULL,                         -- fix | keep
  fix_votes INTEGER NOT NULL, keep_votes INTEGER NOT NULL, decided_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS cells (
  branch TEXT NOT NULL, symptom TEXT NOT NULL,
  n INTEGER NOT NULL, n_fix INTEGER NOT NULL, people INTEGER NOT NULL,
  theta REAL NOT NULL, prior REAL NOT NULL, loo_theta REAL,
  state TEXT NOT NULL DEFAULT '',                -- '' | fix | keep  (inside an adoption zone)
  split TEXT NOT NULL DEFAULT '',                -- '' | hidden (problems disagree clearly) | taste (3:2 each)
  updated_at TEXT NOT NULL,
  PRIMARY KEY(branch, symptom)
);
CREATE TABLE IF NOT EXISTS proposals (
  id INTEGER PRIMARY KEY,
  branch TEXT NOT NULL, symptom TEXT NOT NULL,
  kind TEXT NOT NULL,                            -- exception | new | wording | retract | revert
  action TEXT NOT NULL,                          -- 고침 | 그대로 | 삭제
  path TEXT NOT NULL, content TEXT,              -- file text; NULL deletes the file
  title TEXT NOT NULL, body TEXT NOT NULL DEFAULT '',
  grp TEXT NOT NULL DEFAULT 'default',           -- approver group
  n INTEGER NOT NULL DEFAULT 0, theta REAL, people INTEGER NOT NULL DEFAULT 0, strength REAL NOT NULL DEFAULT 0,
  source TEXT NOT NULL DEFAULT 'votes',          -- votes | seed | revert
  state TEXT NOT NULL DEFAULT 'queued',          -- queued | open | merged | auto-merged | rejected | expired | closed | reverted | failed
  pr_number INTEGER, pr_url TEXT, pr_branch TEXT, head_sha TEXT,
  edited INTEGER NOT NULL DEFAULT 0, manual INTEGER NOT NULL DEFAULT 0,
  asked_sha TEXT,                                -- head for which reviews were last requested
  reverts INTEGER,                               -- proposal this one undoes
  created_at TEXT NOT NULL, opened_at TEXT, resolved_at TEXT, note TEXT
);
CREATE INDEX IF NOT EXISTS proposals_cell ON proposals(branch, symptom);
CREATE TABLE IF NOT EXISTS ledger (
  id INTEGER PRIMARY KEY,
  day TEXT NOT NULL, purpose TEXT NOT NULL, model TEXT,
  cost_usd REAL NOT NULL DEFAULT 0, in_tokens INTEGER, out_tokens INTEGER, duration_ms INTEGER,
  ok INTEGER NOT NULL, note TEXT, created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS daily_steps (
  day TEXT NOT NULL, step TEXT NOT NULL, status TEXT NOT NULL, detail TEXT, at TEXT NOT NULL,
  PRIMARY KEY(day, step)
);
CREATE TABLE IF NOT EXISTS autonomy (
  kind TEXT PRIMARY KEY, level INTEGER NOT NULL DEFAULT 0,
  hold_until TEXT,                               -- level 0 is forced until then (after a revert)
  since TEXT,                                    -- only reviews resolved after this count toward level 1
  updated_at TEXT
);
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT);
"""


def connect(path):
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    conn = sqlite3.connect(path, timeout=30, isolation_level=None)  # autocommit; use tx() for groups
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=NORMAL")
    conn.execute("PRAGMA foreign_keys=ON")
    conn.executescript(SCHEMA)
    return conn


class tx:
    """with tx(conn): several statements commit together or not at all."""

    def __init__(self, conn):
        self.conn = conn

    def __enter__(self):
        self.conn.execute("BEGIN IMMEDIATE")
        return self.conn

    def __exit__(self, exc_type, exc, tb):
        self.conn.execute("ROLLBACK" if exc_type else "COMMIT")
        return False


def stamp(now=None):
    return (now or datetime.datetime.now()).strftime("%Y-%m-%d %H:%M:%S")


def parse_stamp(s):
    return datetime.datetime.strptime(s[:19], "%Y-%m-%d %H:%M:%S")


def token_hash(token):
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def new_token():
    return secrets.token_urlsafe(24)


def add_person(conn, name, role="participant", github="", consent=False, n_daily=None, now=None, token=None):
    """Create a person. Returns (id, token); the token is shown once and only its hash is stored."""
    token = token or new_token()
    cur = conn.execute(
        "INSERT INTO people(name, token_hash, role, github, consent_at, n_daily, created_at) VALUES (?,?,?,?,?,?,?)",
        (name, token_hash(token), role, github, stamp(now) if consent else None, n_daily, stamp(now)))
    return cur.lastrowid, token


def person_by_token(conn, token):
    if not token:
        return None
    return conn.execute("SELECT * FROM people WHERE token_hash=? AND active=1", (token_hash(token),)).fetchone()


def get_meta(conn, key, default=None):
    row = conn.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
    return json.loads(row["value"]) if row else default


def set_meta(conn, key, value):
    conn.execute("INSERT INTO meta(key, value) VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                 (key, json.dumps(value, ensure_ascii=False)))


def step_done(conn, day, step):
    row = conn.execute("SELECT status FROM daily_steps WHERE day=? AND step=?", (day, step)).fetchone()
    return bool(row and row["status"] == "done")


def mark_step(conn, day, step, status, detail="", now=None):
    conn.execute("INSERT INTO daily_steps(day, step, status, detail, at) VALUES (?,?,?,?,?) "
                 "ON CONFLICT(day, step) DO UPDATE SET status=excluded.status, detail=excluded.detail, at=excluded.at",
                 (day, step, status, detail if isinstance(detail, str) else json.dumps(detail, ensure_ascii=False), stamp(now)))

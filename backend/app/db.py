import json
import sqlite3
import threading
import time
import uuid

from .config import DATA

_local = threading.local()

SCHEMA = """
CREATE TABLE IF NOT EXISTS projects(
  id TEXT PRIMARY KEY, name TEXT, status TEXT, ref_key TEXT, fingerprint TEXT, n_frames INTEGER,
  template_path TEXT, fcproj_path TEXT, error TEXT, created REAL);
CREATE TABLE IF NOT EXISTS project_events(id INTEGER PRIMARY KEY AUTOINCREMENT, project_id TEXT, type TEXT, data TEXT, created REAL);
"""

JSON_COLS = {"error", "data"}

# CREATE TABLE IF NOT EXISTS does not add columns to an existing table: add an ALTER TABLE line here
MIGRATIONS: list[str] = []


def conn() -> sqlite3.Connection:
    c = getattr(_local, "c", None)
    if c is None:
        c = _local.c = sqlite3.connect(DATA / "pve.db", timeout=30)
        c.row_factory = sqlite3.Row
        c.execute("PRAGMA journal_mode=WAL")
    return c


def _row(r: sqlite3.Row) -> dict:
    d = dict(r)
    for k in JSON_COLS & d.keys():
        if isinstance(d[k], str):
            try:
                d[k] = json.loads(d[k])
            except ValueError:
                pass
    return d


def q(sql: str, args: tuple = ()) -> list[dict]:
    return [_row(r) for r in conn().execute(sql, args).fetchall()]


def one(sql: str, args: tuple = ()) -> dict | None:
    r = q(sql, args)
    return r[0] if r else None


def run(sql: str, args: tuple = ()) -> int:
    c = conn()
    cur = c.execute(sql, args)
    c.commit()
    return cur.lastrowid


def enc(v):
    return v if v is None or isinstance(v, (str, int, float)) else json.dumps(v)


def new_id() -> str:
    return uuid.uuid4().hex[:12]


def now() -> float:
    return time.time()


def update(table: str, id_: str, **cols) -> None:
    sets = ", ".join(f"{k}=?" for k in cols)
    run(f"UPDATE {table} SET {sets} WHERE id=?", (*[enc(v) for v in cols.values()], id_))


def event(project_id: str, type_: str, data) -> None:
    """One row in project_events: stage durations now, model cost per reel later."""
    run("INSERT INTO project_events(project_id,type,data,created) VALUES(?,?,?,?)", (project_id, type_, json.dumps(data), now()))


def _migrate() -> None:
    for sql in MIGRATIONS:
        try:
            conn().execute(sql)
        except sqlite3.OperationalError:  # column already there
            pass
    conn().commit()


conn().executescript(SCHEMA)
_migrate()

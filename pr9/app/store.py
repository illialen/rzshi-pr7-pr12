"""Довговічний стан workflow й імітатора магазину в одній транзакції."""
import json
import os
import sqlite3
from contextlib import contextmanager, closing
from dataclasses import asdict
from pathlib import Path
from dotenv import load_dotenv
from .state import Run, Step

load_dotenv()
RUNS_DIR=Path(os.getenv("RUNS_DIR","runs"))


@contextmanager
def database(write=False):
    RUNS_DIR.mkdir(parents=True,exist_ok=True)
    with closing(sqlite3.connect(RUNS_DIR/"workflow.sqlite3",timeout=10)) as db:
        with db:
            db.execute("CREATE TABLE IF NOT EXISTS runs(id TEXT PRIMARY KEY, status TEXT, body TEXT)")
            db.execute("CREATE TABLE IF NOT EXISTS shop(id INTEGER PRIMARY KEY, state TEXT NOT NULL)")
            if write:
                db.execute("BEGIN IMMEDIATE")
            yield db


def unpack(body):
    values=json.loads(body)
    values["steps"]=[Step(**step) for step in values["steps"]]
    return Run(**values)


def save(run, db=None):
    if db is None:
        with database(True) as db:
            save(run,db)
        return
    db.execute("INSERT OR REPLACE INTO runs VALUES (?,?,?)",
               (run.run_id,run.status,json.dumps(asdict(run),ensure_ascii=False)))


def load(run_id, db=None):
    if db is None:
        with database() as db:
            return load(run_id,db)
    row=db.execute("SELECT body FROM runs WHERE id=?",(run_id,)).fetchone()
    return unpack(row[0]) if row else None


def list_runs(status=None):
    with database() as db:
        rows=db.execute("SELECT body FROM runs WHERE (? IS NULL OR status=?) ORDER BY rowid DESC",(status,status))
        return [unpack(row[0]) for row in rows]


def shop_state(db):
    row=db.execute("SELECT state FROM shop WHERE id=1").fetchone()
    return json.loads(row[0]) if row else None


def save_shop(db,state):
    db.execute("INSERT OR REPLACE INTO shop VALUES(1,?)",(json.dumps(state,ensure_ascii=False),))

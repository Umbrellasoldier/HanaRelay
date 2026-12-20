"""SQLite is the only authority for claims, generation fences and accepted results."""

import hashlib
import json
import os
import re
import secrets
import sqlite3
import tempfile
import time
from contextlib import closing, contextmanager
from pathlib import Path


class Rejected(ValueError):
    """A policy check failed. Messages contain no task data."""


def require(ok, reason):
    if not ok:
        raise Rejected(reason)


def valid(s):
    return isinstance(s, str) and re.fullmatch(r"[a-z][a-z0-9_-]{0,47}", s) is not None


def digest(text):
    return hashlib.sha256(text.encode()).hexdigest()


def _review_passed(text):
    verdict = "VERDICT: PASS"
    return text == verdict or text.startswith((verdict + "\n", verdict + "\r\n"))


SCHEMA = """
CREATE TABLE IF NOT EXISTS exports(job TEXT PRIMARY KEY, name TEXT UNIQUE);
CREATE TABLE IF NOT EXISTS roster(role TEXT PRIMARY KEY);
CREATE TABLE IF NOT EXISTS paused_unknown(job TEXT PRIMARY KEY);
CREATE TABLE IF NOT EXISTS jobs(
 key TEXT PRIMARY KEY, fingerprint TEXT NOT NULL, state TEXT NOT NULL,
 epoch INTEGER NOT NULL, budget INTEGER NOT NULL, updated REAL NOT NULL,
 evidence TEXT NOT NULL, answer TEXT);
CREATE TABLE IF NOT EXISTS steps(
 job TEXT, role TEXT, phase INTEGER, brief TEXT, estimate INTEGER,
 state TEXT DEFAULT 'waiting', lease TEXT UNIQUE, expires REAL,
 response TEXT, usage INTEGER, reason TEXT, PRIMARY KEY(job,role));
"""


class Ledger:
    def __init__(self, root):
        self.root = Path(root).absolute()
        self.root.mkdir(mode=0o700, parents=True, exist_ok=True)
        info = self.root.stat()
        require(
            not self.root.is_symlink()
            and info.st_uid == os.geteuid()
            and info.st_mode & 0o077 == 0,
            "state directory must be private (0700)",
        )
        self.path = self.root / "ledger.sqlite3"
        require(not self.path.is_symlink(), "unsafe ledger")
        with closing(sqlite3.connect(self.path)) as db:
            os.chmod(self.path, 0o600)
            db.executescript(SCHEMA)

    @contextmanager
    def tx(self):
        with closing(sqlite3.connect(self.path, timeout=5)) as db, db:
            db.row_factory = sqlite3.Row
            db.execute("BEGIN IMMEDIATE")
            yield db

    def configure(self, names):
        require(
            names
            and all(valid(n) and n != "default" for n in names)
            and len(set(names)) == len(names),
            "invalid roster",
        )
        with self.tx() as db:
            old = {r[0] for r in db.execute("SELECT role FROM roster")}
            require(
                not old or old == set(names),
                "roster is fixed; use a separate state directory",
            )
            db.executemany(
                "INSERT OR IGNORE INTO roster VALUES (?)", [(n,) for n in names]
            )

    def _job(self, db, key):
        row = db.execute("SELECT * FROM jobs WHERE key=?", (key,)).fetchone()
        require(row is not None, "unknown job")
        return row

    def submit(
        self, key, text, roles, *, review=None, budget=18000, estimate=5000, briefs=None
    ):
        require(
            valid(key) and type(roles) is list and 1 <= len(roles) <= 2,
            "invalid key or fanout",
        )
        members = roles + ([review] if review is not None else [])
        require(
            all(isinstance(n, str) for n in members)
            and len(set(members)) == len(members),
            "duplicate or invalid role",
        )
        require(
            all(type(n) is int and 0 < n <= 1_000_000_000 for n in (estimate, budget)),
            "invalid budget",
        )
        require(
            briefs is None or (type(briefs) is dict and set(briefs) <= set(members)),
            "invalid brief map",
        )
        for t in (text, *(briefs or {}).values()):
            require(
                isinstance(t, str)
                and t.strip()
                and len(t.encode()) <= 12000
                and not re.search(
                    r"\x00|@(?:file|folder|diff|staged|git|url|directory):", t, re.I
                ),
                "invalid text or context reference",
            )
        offline = review is None and set(roles) <= {"@stats", "@sha256"}
        require(
            offline or estimate * len(members) <= budget,
            "mandatory reservations exceed budget",
        )
        spec = json.dumps(
            [text, roles, review, budget, estimate, briefs], sort_keys=True
        )
        with self.tx() as db:
            allowed = {r[0] for r in db.execute("SELECT role FROM roster")}
            require(offline or set(members) <= allowed, "role not on local roster")
            prior = db.execute(
                "SELECT fingerprint FROM jobs WHERE key=?", (key,)
            ).fetchone()
            if prior:
                require(prior[0] == digest(spec), "key exists with different input")
                return False
            db.execute(
                "INSERT INTO jobs VALUES(?,?,'queued',1,?,?,?,NULL)",
                (key, digest(spec), budget, time.time(), text),
            )
            for role in [*roles, *([review] if review else [])]:
                db.execute(
                    "INSERT INTO steps(job,role,phase,brief,estimate) VALUES(?,?,?,?,?)",
                    (
                        key,
                        role,
                        int(role == review),
                        (briefs or {}).get(role, ""),
                        0 if role.startswith("@") else estimate,
                    ),
                )
            return True

    def jobs(self):
        with self.tx() as db:
            self._expire(db)
            return [
                dict(r)
                for r in db.execute(
                    "SELECT key,state,updated FROM jobs ORDER BY updated DESC,key LIMIT 50"
                )
            ]

    def status(self, key):
        with self.tx() as db:
            self._expire(db)
            job = self._job(db, key)
            report = {k: job[k] for k in ("key", "state", "epoch", "budget", "updated")}
            steps = [
                dict(r)
                for r in db.execute(
                    "SELECT role,phase,state,estimate,usage,reason FROM steps WHERE job=? ORDER BY phase,role",
                    (key,),
                )
            ]
            return dict(
                report,
                steps=steps,
                known_tokens=sum(r["usage"] or 0 for r in steps),
                reserved=sum(
                    r["estimate"]
                    for r in steps
                    if r["state"] in ("running", "unknown") and r["usage"] is None
                ),
            )

    def _mark_unknown(self, db, key, now):
        # Remember the pause only while uncertainty masks the visible job state.
        db.execute(
            "INSERT OR IGNORE INTO paused_unknown SELECT key FROM jobs WHERE key=? AND state='paused'",
            (key,),
        )
        db.execute(
            "UPDATE jobs SET state='unknown',updated=? WHERE key=? AND state!='cancelled'",
            (now, key),
        )

    def _expire(self, db):
        now = time.time()
        for r in db.execute(
            "SELECT DISTINCT job FROM steps WHERE state='running' AND expires<=?",
            (now,),
        ).fetchall():
            self._mark_unknown(db, r[0], now)
        db.execute(
            "UPDATE steps SET state='unknown',reason='lease expired' WHERE state='running' AND expires<=?",
            (now,),
        )

    def claim(self, key):
        with self.tx() as db:
            self._expire(db)
            job = self._job(db, key)
            if job["state"] not in ("queued", "running"):
                return None
            if (
                db.execute(
                    "SELECT COUNT(*) FROM steps WHERE state='running'"
                ).fetchone()[0]
                >= 2
            ):
                return None
            step = db.execute(
                "SELECT * FROM steps WHERE job=? AND state='waiting' AND (role LIKE '@%' OR role NOT IN (SELECT role FROM steps WHERE state='running')) ORDER BY phase,role LIMIT 1",
                (key,),
            ).fetchone()
            if not step:
                return None
            if (
                step["phase"]
                and db.execute(
                    "SELECT 1 FROM steps WHERE job=? AND phase=0 AND state!='done'",
                    (key,),
                ).fetchone()
            ):
                return None
            need = db.execute(
                "SELECT SUM(coalesce(usage,estimate)) FROM steps WHERE job=?", (key,)
            ).fetchone()[0]
            if need > job["budget"]:
                db.execute(
                    "UPDATE jobs SET state='budget_hold', updated=? WHERE key=?",
                    (time.time(), key),
                )
                return None
            lease = secrets.token_hex(16)
            db.execute(
                "UPDATE steps SET lease=?,expires=?,state='running' WHERE job=? AND role=?",
                (lease, time.time() + 165, key, step["role"]),
            )
            db.execute(
                "UPDATE jobs SET state='running', updated=? WHERE key=?",
                (time.time(), key),
            )
            return dict(
                key=key,
                lease=lease,
                epoch=job["epoch"],
                role=step["role"],
                review=bool(step["phase"]),
                brief=step["brief"],
                text=job["evidence"],
            )

    def finish(self, t, text, usage):
        with self.tx() as db:
            self._expire(db)
            job = self._job(db, t["key"])
            step = db.execute(
                "SELECT * FROM steps WHERE job=? AND role=? AND lease=? AND state='running'",
                (t["key"], t["role"], t["lease"]),
            ).fetchone()
            if not step:
                return False
            stale = job["epoch"] != t["epoch"] or job["state"] == "cancelled"
            if (
                type(usage) is not int
                or not 0 <= usage <= 10**12
                or (not usage and not step["role"].startswith("@"))
            ):
                usage = None
            answer = (
                isinstance(text, str)
                and bool(text.strip())
                and len(text.encode()) <= 131072
            )
            completed = answer and usage is not None
            stage = "unknown" if not completed else ("discarded" if stale else "done")
            db.execute(
                "UPDATE steps SET state=?,usage=?,response=?,reason=? WHERE lease=?",
                (
                    stage,
                    usage,
                    text if answer and not stale else None,
                    None if completed else "missing response or usage",
                    t["lease"],
                ),
            )
            if stale:
                return False
            if not completed:
                self._mark_unknown(db, t["key"], time.time())
                return False
            remaining = db.execute(
                "SELECT COUNT(*) FROM steps WHERE job=? AND state!='done'", (t["key"],)
            ).fetchone()[0]
            state = job["state"]
            if not remaining:
                state = (
                    "revise" if step["phase"] and not _review_passed(text) else "ready"
                )
            db.execute(
                "UPDATE jobs SET state=?,updated=? WHERE key=?",
                (state, time.time(), t["key"]),
            )
            return True

    def control(self, key, action):
        with self.tx() as db:
            self._expire(db)
            old = self._job(db, key)["state"]
            if action == "cancel" and old == "cancelled":
                return
            if action == "cancel" and old not in ("accepted", "exported"):
                db.execute("DELETE FROM paused_unknown WHERE job=?", (key,))
                db.execute(
                    "UPDATE jobs SET state='cancelled',epoch=epoch+1,updated=? WHERE key=?",
                    (time.time(), key),
                )
                db.execute(
                    "UPDATE steps SET state='discarded' WHERE job=? AND state='waiting'",
                    (key,),
                )
                return
            if action == "pause" and old in ("queued", "running"):
                new = "paused"
            elif action == "resume" and old == "paused":
                new = "queued"
            else:
                raise Rejected("transition refused")
            db.execute(
                "UPDATE jobs SET state=?,updated=? WHERE key=?", (new, time.time(), key)
            )

    def result(self, key):
        with self.tx() as db:
            self._expire(db)
            job = self._job(db, key)
            return dict(
                state=job["state"],
                answer=job["answer"],
                responses={
                    r[0]: r[1]
                    for r in db.execute(
                        "SELECT role,response FROM steps WHERE job=? AND response IS NOT NULL ORDER BY phase,role",
                        (key,),
                    )
                },
            )

    def accept(self, key, text):
        require(
            isinstance(text, str) and text.strip() and len(text.encode()) <= 131072,
            "empty or oversized final",
        )
        with self.tx() as db:
            job = self._job(db, key)
            if job["state"] in ("accepted", "exported") and job["answer"] == text:
                return
            require(job["state"] == "ready", "not ready for acceptance")
            db.execute(
                "UPDATE jobs SET answer=?,state='accepted',updated=? WHERE key=?",
                (text, time.time(), key),
            )

    def export(self, key, name):
        require(valid(name), "use a plain artifact slug")
        with self.tx() as db:
            job = self._job(db, key)
            require(job["state"] in ("accepted", "exported"), "accept before export")
            path = self.root / (name + ".md")
            prior = db.execute(
                "SELECT name FROM exports WHERE job=?", (key,)
            ).fetchone()
            if not prior:
                require(not os.path.lexists(path), "target exists")
                require(
                    not db.execute(
                        "SELECT 1 FROM exports WHERE name=?", (name,)
                    ).fetchone(),
                    "target reserved",
                )
                db.execute("INSERT INTO exports VALUES(?,?)", (key, name))
            else:
                require(prior[0] == name, "target changed")
        data = job["answer"].encode()
        if not os.path.lexists(path):
            require(job["state"] != "exported", "previously exported artifact removed")
            with tempfile.NamedTemporaryFile(dir=self.root) as f:
                f.write(data)
                f.flush()
                os.fsync(f.fileno())
                try:
                    os.link(f.name, path)
                except FileExistsError:
                    pass
        require(
            not path.is_symlink()
            and path.is_file()
            and path.stat().st_size == len(data)
            and path.read_bytes() == data,
            "artifact conflict",
        )
        with self.tx() as db:
            db.execute(
                "UPDATE jobs SET state='exported',updated=? WHERE key=?",
                (time.time(), key),
            )
        return path

    def reconcile(self, key, role, tokens):
        require(type(tokens) is int and 0 < tokens <= 10**12, "invalid usage")
        with self.tx() as db:
            j = self._job(db, key)
            require(j["state"] == "unknown", "no open reconciliation")
            change = db.execute(
                "UPDATE steps SET usage=?,state='done',reason=NULL WHERE job=? AND role=? AND state='unknown' AND usage IS NULL AND response IS NOT NULL",
                (tokens, key, role),
            )
            require(
                change.rowcount == 1,
                "only an existing answer with missing usage can be reconciled",
            )
            rows = db.execute("SELECT * FROM steps WHERE job=?", (key,)).fetchall()
            if any(s["state"] == "unknown" for s in rows):
                return
            paused = db.execute(
                "DELETE FROM paused_unknown WHERE job=?", (key,)
            ).rowcount
            state = "paused" if paused else "queued"
            if all(s["state"] == "done" for s in rows):
                state = (
                    "revise"
                    if any(
                        s["phase"] and not _review_passed(s["response"]) for s in rows
                    )
                    else "ready"
                )
            db.execute(
                "UPDATE jobs SET state=?,updated=? WHERE key=?",
                (state, time.time(), key),
            )

"""Commands intended for a trusted operator or personal assistant, never raw inbound messages."""

import argparse
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
from pathlib import Path

from .ledger import Ledger, Rejected, require
from .workers import drive

ROUTES = {
    "chat": "direct",
    "quick": "direct",
    "progress": "status",
    "research": "expert",
    "audit": "review",
    "bulk": "script",
    "stop": "cancel",
}


def unique_object(pairs):
    data = dict(pairs)
    require(len(data) == len(pairs), "duplicate JSON property")
    return data


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser(prog="hanarelay")
    verbs = parser.add_subparsers(dest="cmd", required=True)
    verbs.add_parser("demo", help="run two local, deterministic checks")
    verbs.add_parser("route").add_argument("kind", choices=ROUTES)
    verbs.add_parser("jobs", help="latest 50 jobs, no prompt or result text")
    verbs.add_parser("init").add_argument("names", nargs="+")
    for verb in (
        "submit",
        "work",
        "status",
        "result",
        "pause",
        "resume",
        "cancel",
        "accept",
        "export",
        "reconcile",
    ):
        cmd = verbs.add_parser(verb)
        cmd.add_argument("key")
        if verb == "submit":
            cmd.add_argument("--role", action="append", required=True, dest="roles")
            cmd.add_argument("--review")
            cmd.add_argument("--estimate", type=int, default=5000)
            cmd.add_argument("--budget", type=int, default=18000)
            cmd.add_argument("--background", action="store_true")
            cmd.add_argument(
                "--split",
                action="store_true",
                help="stdin JSON with text and per-role briefs",
            )
        if verb == "export":
            cmd.add_argument("name")
        if verb == "reconcile":
            cmd.add_argument("role")
            cmd.add_argument("tokens", type=int)
    a = parser.parse_args()
    if a.cmd == "route":
        return {"path": ROUTES[a.kind]}
    if a.cmd == "demo":
        with tempfile.TemporaryDirectory() as d:
            db = Ledger(d)
            db.submit("demo", "Measure twice. Send once.", ["@stats", "@sha256"])
            drive(db, "demo")
            return db.result("demo")
    root = Path(
        os.environ.get("HANARELAY_HOME", Path.home() / ".local/state/hanarelay")
    ).absolute()
    db = Ledger(root)
    if a.cmd == "jobs":
        return db.jobs()
    if a.cmd == "init":
        db.configure(a.names)
        return {"allowed": a.names}
    k = a.key
    if a.cmd in ("submit", "accept"):
        raw = sys.stdin.buffer.read(131073)
        require(len(raw) <= 131072, "input too long")
        text = raw.decode()
        if a.cmd == "accept":
            db.accept(k, text)
        else:
            briefs = None
            if a.split:
                bundle = json.loads(text, object_pairs_hook=unique_object)
                require(
                    type(bundle) is dict and set(bundle) == {"text", "briefs"},
                    "need text and briefs",
                )
                text, briefs = bundle["text"], bundle["briefs"]
            created = db.submit(
                k,
                text,
                a.roles,
                review=a.review,
                budget=a.budget,
                estimate=a.estimate,
                briefs=briefs,
            )
            if created and a.background:
                subprocess.Popen(
                    [sys.executable, "-B", "-m", "hanarelay", "work", k],
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    start_new_session=True,
                    cwd=Path(__file__).resolve().parents[1],
                    env=dict(os.environ, HANARELAY_HOME=str(root)),
                )
            return dict(db.status(k), created=created)
    elif a.cmd == "result":
        return db.result(k)
    elif a.cmd == "work":
        return drive(db, k)
    elif a.cmd in ("pause", "resume", "cancel"):
        db.control(k, a.cmd)
    elif a.cmd == "export":
        return {"verified": str(db.export(k, a.name))}
    elif a.cmd == "reconcile":
        db.reconcile(k, a.role, a.tokens)
    return db.status(k)


def entry():
    try:
        response = main()
        print(json.dumps(response, ensure_ascii=False, sort_keys=True))
        if sys.argv[1:2] == ["work"] and response["state"] not in (
            "ready",
            "accepted",
            "exported",
        ):
            return 3
    except Rejected as exc:
        print(str(exc), file=sys.stderr)
        return 2
    except (ValueError, RecursionError, OSError, sqlite3.Error):
        print(
            "Invalid input or local I/O error. Check status before resubmitting.",
            file=sys.stderr,
        )
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(entry())

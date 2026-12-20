import concurrent.futures as futures
import tempfile
import unittest
from pathlib import Path

from hanarelay.ledger import Ledger, Rejected


class Cases(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / "store"
        self.db = Ledger(self.root)
        self.db.configure(["writer", "critic", "editor"])

    def submit(self, k="a", **kw):
        return self.db.submit(k, "Green field", kw.pop("roles", ["writer"]), **kw)

    def test_replay_on_independent_connections(self):
        with futures.ThreadPoolExecutor(4) as pool:
            results = list(pool.map(lambda i: self.submit(), range(8)))
        self.assertEqual(results.count(True), 1)
        self.assertFalse(Ledger(self.root).submit("a", "Green field", ["writer"]))
        with self.assertRaises(Rejected):
            self.db.submit("a", "changed", ["writer"])
        self.assertEqual(self.db.status("a")["state"], "queued")
        self.assertNotIn("Green field", str(self.db.status("a")))
        self.assertEqual(self.root.stat().st_mode & 0o077, 0)

    def test_bad_plans(self):
        for roles in (
            [],
            ["writer"] * 2,
            ["not_allowed"],
            ["../writer"],
            ["critic", "writer", "editor"],
            ["@stats", "writer"],
        ):
            with self.assertRaises(Rejected):
                self.submit(roles=roles)
        with self.assertRaises(Rejected):
            self.submit(review="writer")
        with self.assertRaises(Rejected):
            self.submit("../job")
        with self.assertRaises(Rejected):
            self.submit(briefs={"critic": "secret"})
        with self.assertRaises(Rejected):
            self.db.submit("a", "@file:hello", ["writer"])
        with self.assertRaises(Rejected):
            self.submit(budget=4999)
        with self.assertRaises(Rejected):
            self.submit(budget=5000, review="critic")
        with self.assertRaises(Rejected):
            self.submit(estimate=-1)

    def test_roster_fixed(self):
        with self.assertRaises(Rejected):
            self.db.configure(["someone"])

    def test_concurrent_claims(self):
        for k, role in zip(
            ("a", "b", "c", "d"), ("writer", "critic", "editor", "writer")
        ):
            self.submit(k, roles=[role])
        with futures.ThreadPoolExecutor(4) as pool:
            tasks = list(pool.map(self.db.claim, ("a", "b", "c", "d")))
        self.assertEqual(sum(bool(t) for t in tasks), 2)

    def test_scoped_parallel_briefs(self):
        self.submit(
            roles=["writer", "critic"], briefs={"writer": "blue", "critic": "pink"}
        )
        a = self.db.claim("a")
        b = self.db.claim("a")
        self.assertTrue(a and b)
        self.assertEqual({a["brief"], b["brief"]}, {"blue", "pink"})
        self.assertNotEqual(a["lease"], b["lease"])
        self.assertEqual(self.db.status("a")["reserved"], 10000)
        self.assertIsNone(self.db.claim("a"))

    def test_blind_review(self):
        self.submit(review="critic")
        task = self.db.claim("a")
        self.assertIsNone(self.db.claim("a"))
        self.assertTrue(self.db.finish(task, "secret response", 123))
        self.assertFalse(self.db.finish(task, "duplicate", 0))
        b = self.db.claim("a")
        self.assertTrue(b["review"])
        self.assertNotIn("secret response", str(b))
        self.db.finish(b, "VERDICT: PASS\nOk", 5)
        self.assertEqual(self.db.status("a")["state"], "ready")
        self.assertEqual(self.db.status("a")["known_tokens"], 128)

    def test_nonapproval_holds(self):
        self.submit(review="critic")
        self.db.finish(self.db.claim("a"), "draft", 2)
        self.db.finish(self.db.claim("a"), "not a pass", 1)
        self.assertEqual(self.db.status("a")["state"], "revise")

    def test_only_literal_first_line_approves_review(self):
        cases = [
            ("VERDICT: PASS", "ready"),
            ("VERDICT: PASS\r\nDetails", "ready"),
            ("\nVERDICT: PASS", "revise"),
            (" VERDICT: PASS", "revise"),
            ("VERDICT: PASS\t", "revise"),
            ("VERDICT: PASS \r\nDetails", "revise"),
        ]
        for usage in (1, None):
            for i, (text, expected) in enumerate(cases):
                with self.subTest(usage=usage, text=text):
                    key = f"review-{usage or 0}-{i}"
                    self.submit(key, review="critic")
                    self.db.finish(self.db.claim(key), "draft", 2)
                    self.db.finish(self.db.claim(key), text, usage)
                    if usage is None:
                        self.db.reconcile(key, "critic", 1)
                    self.assertEqual(self.db.status(key)["state"], expected)

    def test_partial_failure_no_replay(self):
        self.submit(roles=["editor", "writer"])
        a = self.db.claim("a")
        b = self.db.claim("a")
        self.db.finish(a, None, None)
        self.db.finish(b, "ok", 51)
        status = self.db.status("a")
        self.assertEqual(status["state"], "unknown")
        self.assertEqual((status["reserved"], status["known_tokens"]), (5000, 51))
        self.assertIsNone(self.db.claim("a"))

    def test_actual_overrun_blocks_review_dispatch(self):
        self.submit(review="critic", budget=10000)
        self.db.finish(self.db.claim("a"), "draft", 6100)
        self.assertIsNone(self.db.claim("a"))
        self.assertEqual(self.db.status("a")["state"], "budget_hold")

    def test_stop_fences_late_charge(self):
        self.submit()
        t = self.db.claim("a")
        self.db.control("a", "cancel")
        self.assertEqual(self.db.status("a")["state"], "cancelled")
        self.assertFalse(self.db.finish(t, "late", 700))
        self.assertEqual(self.db.status("a")["known_tokens"], 700)
        with self.assertRaises(Rejected):
            self.db.control("a", "resume")

    def test_pause_and_resume(self):
        self.submit(review="critic")
        t = self.db.claim("a")
        self.db.control("a", "pause")
        self.db.finish(t, "ok", 2)
        self.assertIsNone(self.db.claim("a"))
        self.db.control("a", "resume")
        self.assertTrue(self.db.claim("a")["review"])

    def test_reconcile_keeps_reviewer_paused(self):
        self.submit(review="critic")
        task = self.db.claim("a")
        self.db.control("a", "pause")
        self.db.finish(task, "draft", None)
        self.assertEqual(self.db.status("a")["state"], "unknown")
        Ledger(self.root).reconcile("a", "writer", 5)
        self.assertIsNone(self.db.claim("a"))
        self.assertEqual(self.db.status("a")["state"], "paused")
        self.db.control("a", "resume")
        self.assertTrue(self.db.claim("a")["review"])

    def test_reconcile_keeps_waiting_worker_paused(self):
        self.submit(roles=["writer", "editor"])
        task = self.db.claim("a")
        self.db.control("a", "pause")
        self.db.finish(task, "draft", None)
        Ledger(self.root).reconcile("a", task["role"], 5)
        self.assertIsNone(self.db.claim("a"))
        self.db.control("a", "resume")
        self.assertNotEqual(self.db.claim("a")["role"], task["role"])

    def test_pause_survives_reconcile_then_sibling_finish(self):
        self.submit(roles=["writer", "editor"], review="critic")
        task = self.db.claim("a")
        sibling = self.db.claim("a")
        self.db.control("a", "pause")
        Ledger(self.root).finish(task, "draft", None)
        Ledger(self.root).reconcile("a", task["role"], 5)
        state = self.db.status("a")["state"]
        self.assertTrue(self.db.finish(sibling, "notes", 3))
        self.assertIsNone(Ledger(self.root).claim("a"))
        self.assertEqual(state, "paused")
        self.assertEqual(self.db.status("a")["state"], "paused")
        self.db.control("a", "resume")
        self.assertTrue(self.db.claim("a")["review"])

    def test_paused_reconciliation_can_complete_job(self):
        self.submit()
        task = self.db.claim("a")
        self.db.control("a", "pause")
        self.db.finish(task, "draft", None)
        Ledger(self.root).reconcile("a", "writer", 5)
        self.assertEqual(self.db.status("a")["state"], "ready")

    def test_expired_lease(self):
        self.submit()
        t = self.db.claim("a")
        with self.db.tx() as c:
            c.execute("UPDATE steps SET expires=0")
        self.assertEqual(self.db.status("a")["state"], "unknown")
        self.assertFalse(self.db.finish(t, "late", 15))
        self.assertIsNone(self.db.claim("a"))

    def test_missing_usage(self):
        self.submit()
        t = self.db.claim("a")
        self.db.finish(t, "ok", None)
        self.assertEqual(self.db.status("a")["state"], "unknown")
        self.assertEqual(self.db.status("a")["reserved"], 5000)

    def test_accept_and_export(self):
        self.submit()
        with self.assertRaises(Rejected):
            self.db.accept("a", "not ready")
        self.db.finish(self.db.claim("a"), "ok", 90)
        self.db.accept("a", "final")
        self.db.accept("a", "final")
        with self.assertRaises(Rejected):
            self.db.accept("a", "replace")
        with self.assertRaises(Rejected):
            self.db.control("a", "cancel")
        out = self.db.export("a", "report")
        self.assertEqual(out.read_text(), "final")
        self.assertEqual(out, self.db.export("a", "report"))
        self.assertEqual(self.db.status("a")["state"], "exported")
        out.write_text("another")
        with self.assertRaises(Rejected):
            self.db.export("a", "report")
        self.assertEqual(out.read_text(), "another")

    def test_export_binding_and_conflict(self):
        for k in ("one", "two"):
            self.submit(k)
            self.db.finish(self.db.claim(k), "ok", 60)
            self.db.accept(k, "same")
        with self.assertRaises(Rejected):
            self.db.export("one", "../bad")
        self.assertEqual(self.db.status("one")["state"], "accepted")
        self.db.export("one", "report")
        with self.assertRaises(Rejected):
            self.db.export("two", "report")
        with self.assertRaises(Rejected):
            self.db.export("one", "other")

    def test_ambiguous_outcome_can_only_reconcile_to_existing_artifact(self):
        self.submit()
        t = self.db.claim("a")
        self.db.finish(t, "draft", None)
        with self.assertRaises(Rejected):
            self.db.accept("a", "invented")
        self.db.reconcile("a", "writer", 220)
        self.assertEqual(self.db.status("a")["state"], "ready")
        with self.assertRaises(Rejected):
            self.db.reconcile("a", "writer", 44)

    def test_offline_worker(self):
        from hanarelay.workers import drive

        self.submit(roles=["@stats", "@sha256"])
        drive(self.db, "a")
        self.assertEqual(self.db.status("a")["state"], "ready")
        self.assertEqual(self.db.status("a")["known_tokens"], 0)
        import hashlib

        result = self.db.result("a")["responses"]
        self.assertEqual(result["@sha256"], hashlib.sha256(b"Green field").hexdigest())
        self.assertIn("words=2", result["@stats"])

    def test_parallel_then_review(self):
        from threading import Barrier

        from hanarelay.workers import drive

        barrier = Barrier(2)
        done = []

        def fn(t):
            if t["review"]:
                self.assertCountEqual(done, ["writer", "editor"])
                return "VERDICT: PASS", 50
            barrier.wait(timeout=2)
            done.append(t["role"])
            return "opinion", 10

        self.submit(roles=["writer", "editor"], review="critic")
        drive(self.db, "a", fn)
        self.assertEqual(self.db.status("a")["state"], "ready")
        self.assertEqual(self.db.status("a")["known_tokens"], 70)

    def test_worker_exception(self):
        from hanarelay.workers import drive

        self.submit()
        calls = []

        def bad(t):
            calls.append(1)
            raise TimeoutError("private")

        drive(self.db, "a", bad)
        drive(self.db, "a", bad)
        self.assertEqual(calls, [1])
        self.assertEqual(self.db.status("a")["state"], "unknown")
        self.assertNotIn("private", str(self.db.status("a")))

    def test_local_transport_and_bound_usage(self):
        import sqlite3

        from hanarelay.workers import chat_args, receipt

        path = self.root / "profile.db"
        cmd = chat_args("hermes", "writer", self.root)
        self.assertIn("--run-budget", cmd)
        self.assertNotIn("stream-json", cmd)
        self.assertEqual(cmd[-2:], ["--query-file", "-"])
        db = sqlite3.connect(path)
        self.addCleanup(db.close)
        db.executescript("""
            create table sessions(id,source,started_at,ended_at,end_reason,input_tokens,output_tokens,tool_call_count,api_call_count);
            create table messages(session_id,role,content,finish_reason);
            insert into sessions values ('s','oneshot',10,15,'cli_close',10,5,0,1);
            insert into messages values ('s','user','unique marker',NULL);
            insert into messages values ('s','assistant','real response','stop');
        """)
        self.assertEqual(receipt(path, "unique marker", 10), ("real response", 15))
        for nonce, when in [("other", 10), ("unique marker", 40)]:
            with self.assertRaises(Rejected):
                receipt(path, nonce, when)
        for statement in [
            "update sessions set tool_call_count=1",
            "update messages set finish_reason='length'",
            "insert into sessions select * from sessions",
        ]:
            db.execute(statement)
            db.commit()
            with self.assertRaises(Rejected):
                receipt(path, "unique marker", 10)
            db.execute("delete from sessions where rowid>1")
            db.execute("update sessions set tool_call_count=0")
            db.execute(
                "update messages set finish_reason='stop' where role='assistant'"
            )
            db.commit()
        db.execute("update sessions set input_tokens=NULL")
        db.commit()
        self.assertEqual(receipt(path, "unique marker", 10), ("real response", None))

    def test_prompt_isolation(self):
        from hanarelay.workers import prompt

        self.submit(review="critic", briefs={"writer": "blue", "critic": "pink"})
        t = self.db.claim("a")
        self.db.finish(t, "private", 80)
        text = prompt(self.db.claim("a"))
        self.assertIn("pink", text)
        self.assertIn("VERDICT: PASS", text)
        self.assertNotIn("blue", text)
        self.assertNotIn("private", text)

    def test_profile_workspace_is_exclusive(self):
        self.submit("one")
        self.submit("two", roles=["writer", "editor"])
        first = self.db.claim("one")
        other = self.db.claim("two")
        self.assertEqual(other["role"], "editor")
        self.db.finish(other, "done", 30)
        self.assertIsNone(self.db.claim("two"))
        self.db.finish(first, "done", 40)
        self.assertEqual(self.db.claim("two")["role"], "writer")

    def test_one_free_slot_unknown_retains_estimate(self):
        self.submit("one")
        self.submit("two", roles=["editor"])
        self.submit("three", roles=["critic"])
        self.db.claim("one")
        with futures.ThreadPoolExecutor(2) as pool:
            claimed = [r for r in pool.map(self.db.claim, ["two", "three"]) if r]
        self.assertEqual(len(claimed), 1)
        t = claimed[0]
        self.db.finish(t, None, None)
        self.assertEqual(self.db.status(t["key"])["reserved"], 5000)
        self.assertIsNone(self.db.claim(t["key"]))
        self.assertIsNotNone(self.db.claim("three" if t["key"] == "two" else "two"))

    def test_result_does_not_report_a_dead_worker_as_live(self):
        self.submit()
        self.db.claim("a")
        with self.db.tx() as db:
            db.execute("UPDATE steps SET expires=0")
        self.assertEqual(self.db.result("a")["state"], "unknown")

    def test_blind_review_holds_after_accounting_recovery(self):
        self.submit(review="critic")
        self.db.finish(self.db.claim("a"), "ok", 120)
        self.db.finish(self.db.claim("a"), "VERDICT: REVISE", None)
        self.db.reconcile("a", "critic", 190)
        self.assertEqual(self.db.status("a")["state"], "revise")
        with self.assertRaises(Rejected):
            self.db.accept("a", "final")

import json
import os
import tempfile
import sqlite3
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from http.client import HTTPConnection
from unittest.mock import patch
from server import Server, IST, Handler


class BookingTests(unittest.TestCase):
    @classmethod
    def start(cls):
        cls.server = Server(cls.path, 0)
        threading.Thread(
            target=cls.server.serve_forever, args=(0.03,), daemon=True
        ).start()

    @classmethod
    def stop(cls):
        cls.server.shutdown()
        cls.server.server_close()

    @classmethod
    def setUpClass(cls):
        cls.folder = tempfile.TemporaryDirectory()
        cls.path = cls.folder.name + "/test.db"
        with patch.dict(os.environ, RAIL_ADMIN_PASSWORD="admin-test-only"):
            cls.start()
        cls.quiet = patch.object(Handler, "log_request", lambda *args: None)
        cls.quiet.start()
        cls.day = str(datetime.now(IST).date() + timedelta(days=2))
        cls.users = [
            cls.call(
                "register", username=f"user{i}", password="test-password", role="admin"
            )[2]
            for i in range(20)
        ]

    @classmethod
    def tearDownClass(cls):
        cls.stop()
        cls.folder.cleanup()
        cls.quiet.stop()

    @classmethod
    def call(cls, url, cookie="", **body):
        client = HTTPConnection("127.0.0.1", cls.server.server_port, timeout=10)
        client.request(
            "POST" if body else "GET",
            "/api/" + url,
            json.dumps(body) if body else None,
            {"Content-Type": "application/json", "Cookie": cookie},
        )
        r = client.getresponse()
        result = (
            r.status,
            json.loads(r.read()),
            r.getheader("Set-Cookie", "").split(";")[0],
        )
        client.close()
        return result

    def setUp(self):
        with sqlite3.connect(self.path) as db:
            db.execute("DELETE FROM bookings")

    def hold(self, seat, i=0, **extra):
        args = dict(
            day=self.day,
            train="12001",
            seat=seat,
            cabin="Sleeper",
            request_id=f"request-{seat}-{i}",
        )
        return self.call("hold", self.users[i], **(args | extra))

    def free(self):
        return self.call(f"search?origin=Ahmedabad&destination=Mumbai&day={self.day}")[
            1
        ][0]["cabins"]["Sleeper"]["free"]

    def race(self, n, fn):
        gate = threading.Barrier(n)

        def run(i):
            gate.wait()
            return fn(i)

        with ThreadPoolExecutor(n) as pool:
            return list(pool.map(run, range(n)))

    def test_same_seat_twenty_passengers(self):
        results = self.race(20, lambda i: self.hold(1, i))
        self.assertEqual(sorted(r[0] for r in results), [200] + [409] * 19)
        winner = next(i for i, r in enumerate(results) if r[0] == 200)
        ref = results[winner][1]["ref"]
        attempts = self.race(
            20,
            lambda i: self.call("confirm", self.users[i], ref=ref, payment="success"),
        )
        self.assertEqual(sorted(r[0] for r in attempts), [200] + [404] * 19)
        self.assertEqual(attempts[winner][1]["status"], "confirmed")
        self.assertNotIn(1, self.free())
        print("20 accounts → 1 hold, 19 conflicts, 1 successful confirmation")

    def test_expiry_and_reallocation(self):
        self.server.ttl = 0.35
        try:
            old = self.hold(2)[1]
            self.assertNotIn(2, self.free())
            time.sleep(0.42)
        finally:
            self.server.ttl = 180
        self.assertIn(2, self.free())
        self.assertEqual(self.hold(2, 1)[0], 200)
        self.assertEqual(
            self.call("confirm", self.users[0], ref=old["ref"], payment="success")[0],
            409,
        )
        self.assertEqual(self.hold(2)[1]["status"], "expired")
        self.assertNotIn(2, self.free())

    def test_duplicate_payment_and_decline(self):
        ref = self.hold(3)[1]["ref"]
        self.assertEqual(
            self.call("confirm", self.users[0], ref=ref, payment="decline")[0], 402
        )
        self.assertEqual(self.hold(3)[1]["status"], "held")
        results = self.race(
            16,
            lambda _: self.call("confirm", self.users[0], ref=ref, payment="success"),
        )
        self.assertTrue(
            all(r[0] == 200 and r[1]["ref"] == ref and r[1]["paid"] for r in results)
        )
        self.assertEqual(len({r[1]["paid"] for r in results}), 1)
        history = self.call("history", self.users[0])[1]
        self.assertEqual(sum(b["ref"] == ref for b in history), 1)
        print("16 concurrent retries → 1 reference and 1 payment timestamp")

    def test_cancel_and_refund_once(self):
        ref = self.hold(4)[1]["ref"]
        self.call("confirm", self.users[0], ref=ref, payment="success")
        self.assertNotIn(4, self.free())
        first = self.call("cancel", self.users[0], ref=ref)[1]
        self.assertTrue(first["refunded"])
        self.assertIn(4, self.free())
        self.assertEqual(self.hold(4, 2)[0], 200)
        self.assertEqual(self.call("cancel", self.users[0], ref=ref)[1], first)
        self.assertNotIn(4, self.free())
        self.assertEqual(
            self.call("confirm", self.users[0], ref=ref, payment="success")[0], 409
        )

    def test_authorization(self):
        ref = self.hold(5)[1]["ref"]
        self.assertEqual(self.call("history")[0], 401)
        self.assertEqual(self.call("admin", self.users[0])[0], 403)
        self.assertEqual(self.call("cancel", self.users[1], ref=ref)[0], 404)
        self.assertNotIn(ref, str(self.call("history", self.users[1])[1]))
        admin = self.call("login", username="admin", password="admin-test-only")[2]
        self.assertIn(ref, str(self.call("admin", admin)[1]))
        self.call("logout", admin, end=True)
        self.assertEqual(self.call("admin", admin)[0], 401)

    def test_interrupted_response_restart_and_retry(self):
        old = self.hold(6)[1]
        self.stop()
        self.start()
        self.assertEqual(self.hold(6)[1], old)
        self.assertEqual(self.hold(7, request_id=old["request_id"])[0], 409)
        self.assertEqual(self.hold(6, 1, cabin="AC 2 Tier")[0], 200)
        self.assertEqual(self.hold(6, 2, train="12002")[0], 200)
        self.assertEqual(
            self.hold(6, 3, day=str(datetime.now(IST).date() + timedelta(days=3)))[0],
            200,
        )

    def test_invalid_seat_date_and_fare_tampering(self):
        self.assertEqual(self.hold(17)[0], 400)
        self.assertEqual(self.hold(9, day="2000-01-01")[0], 400)
        self.assertEqual(self.hold(9, fare=1)[1]["fare"], 390)

    def test_confirm_cancel_race(self):
        ref = self.hold(8)[1]["ref"]
        responses = self.race(
            2,
            lambda i: self.call(
                ["confirm", "cancel"][i], self.users[0], ref=ref, payment="success"
            ),
        )
        self.assertEqual(responses[1][1]["status"], "cancelled")
        self.assertEqual(bool(responses[1][1]["refunded"]), responses[0][0] == 200)
        self.assertIn(8, self.free())

    def test_database_failure_rolls_back(self):
        ref = self.hold(10)[1]["ref"]
        db = sqlite3.connect(self.path)
        try:
            db.execute("""CREATE TRIGGER payment_fault AFTER UPDATE OF paid ON bookings
                BEGIN SELECT RAISE(ABORT, 'simulated failure'); END""")
            status = self.call("confirm", self.users[0], ref=ref, payment="success")[0]
            self.assertEqual(status, 503)
            db.execute("DROP TRIGGER payment_fault")
        finally:
            db.close()
        retry = self.hold(10)[1]
        self.assertEqual(retry["status"], "held")
        self.assertIsNone(retry["paid"])
        self.assertEqual(
            self.call("confirm", self.users[0], ref=ref, payment="success")[1][
                "status"
            ],
            "confirmed",
        )

    def test_fifo_queue_and_no_barging(self):
        owner = self.hold(12)[1]
        a = self.hold(12, 1, waitlist=True)[1]
        b = self.hold(12, 2, waitlist=True)[1]
        self.assertEqual(a["status"], "waiting")
        self.assertEqual(
            self.call("confirm", self.users[2], ref=b["ref"], payment="success")[0], 409
        )
        self.assertEqual(
            self.hold(12, 2, waitlist=True, request_id="another-id")[0], 409
        )
        self.call("cancel", self.users[0], ref=owner["ref"])
        self.assertEqual(self.hold(12, 3)[0], 409)
        self.assertEqual(self.hold(12, 1, waitlist=True)[1]["status"], "held")
        self.assertEqual(self.hold(12, 2, waitlist=True)[1]["status"], "waiting")
        self.call("cancel", self.users[1], ref=a["ref"])
        self.assertEqual(
            self.call("confirm", self.users[2], ref=b["ref"], payment="success")[1][
                "status"
            ],
            "confirmed",
        )
        self.assertNotIn(12, self.free())

    def test_expiry_promotes_waiter_without_search(self):
        self.server.ttl = 0.5
        try:
            self.hold(13)
            wait = self.hold(13, 1, waitlist=True)[1]
        finally:
            self.server.ttl = 180
        deadline = time.monotonic() + 4
        with sqlite3.connect(self.path) as db:
            while time.monotonic() < deadline:
                state = db.execute(
                    "SELECT status FROM bookings WHERE ref=?", (wait["ref"],)
                ).fetchone()[0]
                if state == "held":
                    break
                time.sleep(0.05)
        self.assertEqual(state, "held")
        self.assertNotIn(13, self.free())

    def test_parallel_account_limit(self):
        replies = self.race(12, lambda i: self.hold(i + 1))
        self.assertEqual(sorted(r[0] for r in replies), [200] * 6 + [409] * 6)
        self.assertEqual(len(self.free()), 10)

    def test_waiter_withdrawal(self):
        owner = self.hold(15)[1]
        waiter = self.hold(15, 1, waitlist=True)[1]
        self.call("cancel", self.users[1], ref=waiter["ref"])
        self.assertNotIn(15, self.free())
        self.call("cancel", self.users[0], ref=owner["ref"])
        self.assertIn(15, self.free())

    def test_lost_payment_response(self):
        from http.client import RemoteDisconnected

        ref = self.hold(14)[1]["ref"]

        def drop(handler, *args):
            # Handler.reply runs only after the transaction leaves its context.
            handler.close_connection = True

        with patch.object(Handler, "reply", drop):
            with self.assertRaises(RemoteDisconnected):
                self.call("confirm", self.users[0], ref=ref, payment="success")
        history = self.call("history", self.users[0])[1]
        self.assertEqual(len(history), 1)
        self.assertEqual(history[0]["status"], "confirmed")
        retry = self.call("confirm", self.users[0], ref=ref, payment="success")
        self.assertEqual(retry[1], history[0])
        self.assertNotIn(14, self.free())

    def test_full_coach_and_recovery(self):
        holds = self.race(16, lambda i: self.hold(i + 1, i))
        self.assertEqual([r[0] for r in holds], [200] * 16)
        self.assertEqual(self.free(), [])
        self.assertEqual(self.hold(16, 19)[0], 409)

        def act(i, action):
            return self.call(
                action, self.users[i], ref=holds[i][1]["ref"], payment="success"
            )

        paid = self.race(16, lambda i: act(i, "confirm"))
        self.assertEqual([r[1]["status"] for r in paid], ["confirmed"] * 16)
        self.assertEqual(len({r[1]["ref"] for r in paid}), 16)
        self.assertEqual(self.free(), [])
        cancelled = self.race(16, lambda i: act(i, "cancel"))
        self.assertTrue(all(r[1]["refunded"] for r in cancelled))
        self.assertEqual(self.free(), list(range(1, 17)))

    def test_session_expiry_and_origin(self):
        session = self.call("login", username="user18", password="test-password")[2]
        import hashlib

        with sqlite3.connect(self.path) as db:
            db.execute(
                "UPDATE sessions SET expires=0 WHERE digest=?",
                (hashlib.sha256(session.split("=")[1].encode()).hexdigest(),),
            )
        self.assertEqual(self.call("history", session)[0], 401)
        client = HTTPConnection("127.0.0.1", self.server.server_port, timeout=5)
        client.request(
            "POST",
            "/api/logout",
            "{}",
            {
                "Content-Type": "application/json",
                "Origin": "https://example.invalid",
                "Cookie": self.users[18],
            },
        )
        result = client.getresponse()
        self.assertEqual(result.status, 403)
        result.read()
        client.close()
        self.assertEqual(self.call("history", self.users[18])[0], 200)

    def test_throttle_and_recovery(self):
        from server import RequestLimits

        limits = RequestLimits()
        with patch.object(self.server, "limits", limits):
            for _ in range(120):
                limits.check(("booking", "user19"), 120)
            self.assertEqual(self.hold(3, 19)[0], 429)
            self.assertIn(3, self.free())
            self.assertEqual(self.hold(4, 18)[0], 200)
            with limits.lock:
                events = limits.windows[("booking", "user19")]
                for i in range(len(events)):
                    events[i] -= 61
            self.assertEqual(self.hold(3, 19)[0], 200)

    def test_registration_rolls_back_if_session_fails(self):
        with sqlite3.connect(self.path) as db:
            db.execute("""CREATE TRIGGER session_fault BEFORE INSERT ON sessions
                          BEGIN SELECT RAISE(ABORT,'session unavailable'); END""")
            try:
                self.assertEqual(
                    self.call(
                        "register", username="new_test", password="sample-test-password"
                    )[0],
                    503,
                )
                self.assertIsNone(
                    db.execute(
                        "SELECT username FROM users WHERE username='new_test'"
                    ).fetchone()
                )
            finally:
                db.execute("DROP TRIGGER session_fault")

    def test_search_across_cabins_and_date_bounds(self):
        base = "search?origin=Ahmedabad&destination=Mumbai&day="
        self.hold(11)
        services = self.call(base + self.day)[1]
        self.assertEqual(len(services), 3)
        self.assertEqual(
            [len(c["free"]) for c in services[0]["cabins"].values()], [15, 12, 8]
        )
        self.assertEqual(len(services[1]["cabins"]["Sleeper"]["free"]), 16)
        self.assertTrue(services[2]["overnight"])
        self.assertEqual(self.call(base + "2027-02-30")[0], 400)
        self.assertEqual(
            self.call(base + str(datetime.now(IST).date() + timedelta(days=92)))[0], 400
        )

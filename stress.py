"""Repeat a hot-seat workload on an isolated local HTTP server."""

import platform
import sqlite3
from statistics import median, quantiles
from time import perf_counter
from test_railwire import BookingTests


def run(rounds=25):
    suite = BookingTests()
    suite.setUpClass()
    latencies = []
    try:

        def attempt(i):
            start = perf_counter()
            reply = suite.hold(1, i, request_id=f"burst-{n:03}-{i:02}")
            latencies.append(1000 * (perf_counter() - start))
            return reply

        start = perf_counter()
        for n in range(rounds):
            responses = suite.race(20, attempt)
            suite.assertEqual(sorted(x[0] for x in responses), [200] + [409] * 19)
            winner = next(i for i, x in enumerate(responses) if x[0] == 200)
            cookie = suite.users[winner]
            ref = responses[winner][1]["ref"]
            paid = suite.call("confirm", cookie, ref=ref, payment="success")
            suite.assertEqual(paid[1]["status"], "confirmed")
            suite.assertNotIn(1, suite.free())
            suite.assertEqual(
                suite.call("cancel", cookie, ref=ref)[1]["status"], "cancelled"
            )
            suite.assertEqual(len(suite.free()), 16)
        elapsed = perf_counter() - start
        with sqlite3.connect(suite.path) as db:
            suite.assertEqual(db.execute("PRAGMA integrity_check").fetchone()[0], "ok")
            suite.assertEqual(
                db.execute("SELECT count(*) FROM bookings").fetchone()[0], rounds
            )
            suite.assertEqual(
                db.execute(
                    "SELECT count(*) FROM bookings WHERE paid IS NOT NULL AND refunded IS NOT NULL AND status='cancelled'"
                ).fetchone()[0],
                rounds,
            )
        print(
            f"Python {platform.python_version()} / SQLite {sqlite3.sqlite_version} / {platform.system()} loopback"
        )
        print(f"{rounds} rounds x 20 concurrent users = {len(latencies)} hold requests")
        print(
            f"{rounds} winners, {rounds*19} conflicts, {rounds} confirmations and {rounds} refunds"
        )
        print(
            "Zero double allocations. All 16 seats free after every round. SQLite integrity check OK."
        )
        print(
            f"Hold latency p50 {median(latencies):.1f} ms | p95 {quantiles(latencies,n=100,method='inclusive')[94]:.1f} ms"
        )
        print(
            f"Total elapsed including confirmations, cancellations and inventory checks: {elapsed:.2f} s"
        )
    finally:
        suite.tearDownClass()


if __name__ == "__main__":
    run()

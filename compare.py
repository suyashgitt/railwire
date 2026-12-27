"""Compare two safe claims on one SQLite seat. This is a database microbenchmark."""

import sqlite3
import tempfile
import threading
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from statistics import median
from time import perf_counter

CLIENTS = 12
ROUNDS = 10


def claim(path, gate, method, client):
    with closing(sqlite3.connect(path, timeout=8, isolation_level=None)) as db:
        gate.wait(timeout=15)
        start = perf_counter()
        if method == "lock_then_check":
            with db:
                db.execute("BEGIN IMMEDIATE")
                won = (
                    db.execute("SELECT owner FROM seat WHERE id=1").fetchone()[0]
                    is None
                )
                if won:
                    db.execute("UPDATE seat SET owner=? WHERE id=1", (client,))
        else:
            won = (
                db.execute(
                    "UPDATE seat SET owner=? WHERE id=1 AND owner IS NULL", (client,)
                ).rowcount
                == 1
            )
        return won, 1000 * (perf_counter() - start)


def run():
    samples = {"lock_then_check": [], "conditional_update": []}
    with tempfile.TemporaryDirectory() as folder:
        path = folder + "/claims.db"
        with closing(
            sqlite3.connect(path, isolation_level=None)
        ) as db, ThreadPoolExecutor(CLIENTS) as pool:
            db.executescript(
                "PRAGMA journal_mode=WAL; CREATE TABLE seat(id INTEGER PRIMARY KEY,owner INTEGER); INSERT INTO seat VALUES(1,NULL);"
            )
            for n in range(ROUNDS):
                order = list(samples)
                if n % 2:
                    order.reverse()
                for method in order:
                    db.execute("UPDATE seat SET owner=NULL")
                    gate = threading.Barrier(CLIENTS)
                    tasks = [
                        pool.submit(claim, path, gate, method, i)
                        for i in range(CLIENTS)
                    ]
                    results = [t.result() for t in tasks]
                    winners = [i for i, (won, _) in enumerate(results) if won]
                    stored = db.execute("SELECT owner FROM seat").fetchone()[0]
                    if winners != [stored]:
                        raise RuntimeError(
                            f"{method}: winners={winners}, owner={stored}"
                        )
                    samples[method].extend(ms for _, ms in results)
    print(
        f"SQLite {sqlite3.sqlite_version}, WAL, {CLIENTS} simultaneous connections per round"
    )
    for method, values in samples.items():
        print(
            f"{method}: {ROUNDS}/{ROUNDS} rounds with one matching owner, {len(values)} claims, median {median(values):.2f} ms"
        )


if __name__ == "__main__":
    run()

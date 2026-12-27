"""Railwire local reservation service. All money and schedules are simulated."""

import hashlib
import threading
from collections import deque
import hmac
import json
import os
import re
import secrets
import sqlite3
import time
from contextlib import closing
from datetime import date, datetime, timedelta, timezone
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit, parse_qsl

ROOT = Path(__file__).resolve().parent
IST = timezone(timedelta(hours=5, minutes=30))
CABINS = {"Sleeper": (16, 390), "AC 3 Tier": (12, 845), "AC 2 Tier": (8, 1260)}
TRAINS = {}
for a, b, hours, name in [
    ("Ahmedabad", "Mumbai", 6, "Sabarmati"),
    ("Vijayawada", "Hyderabad", 5, "Krishna"),
    ("New Delhi", "Ahmedabad", 12, "Aravalli"),
    ("Mumbai", "New Delhi", 15, "Western"),
    ("Hyderabad", "Mumbai", 13, "Deccan"),
    ("Vijayawada", "Chennai", 7, "Coromandel"),
]:
    for start, end in [(a, b), (b, a)]:
        for dep, suffix in [(6, "Express"), (14, "Superfast"), (21, "Mail")]:
            code = str(12001 + len(TRAINS))
            TRAINS[code] = dict(
                train=code,
                name=f"{name} {suffix}",
                origin=start,
                destination=end,
                departure=f"{dep:02}:15",
                arrival=f"{(dep+hours)%24:02}:15",
                overnight=dep + hours >= 24,
                hours=hours,
            )


def connect(path):
    db = sqlite3.connect(path, timeout=8, isolation_level=None)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys=ON")
    return db


def password_hash(password, salt):
    return hashlib.scrypt(password.encode(), salt=salt, n=16384, r=8, p=1)


def initialize(path):
    with closing(connect(path)) as db:
        db.executescript((ROOT / "schema.sql").read_text())
        password = os.getenv("RAIL_ADMIN_PASSWORD")
        if password:
            if len(password) < 10 or len(password) > 128:
                raise ValueError("Admin password must contain 10–128 characters")
            salt = secrets.token_bytes(16)
            db.execute(
                "INSERT OR IGNORE INTO users VALUES(?,?,?,'admin')",
                ("admin", salt, password_hash(password, salt)),
            )


class Error(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status


def require(condition, message="Invalid request", status=400):
    if not condition:
        raise Error(status, message)


def departure(train, day):
    return (
        datetime.fromisoformat(day + "T" + train["departure"])
        .replace(tzinfo=IST)
        .timestamp()
    )


def available(db, train, day, now):
    used = db.execute(
        """SELECT cabin,seat FROM bookings WHERE train=? AND day=?
        AND (status='confirmed' OR (status='held' AND expires>?))""",
        (train, day, now),
    )
    taken = {(row[0], row[1]) for row in used}
    return {
        c: dict(
            fare=price,
            capacity=n,
            free=[s for s in range(1, n + 1) if (c, s) not in taken],
        )
        for c, (n, price) in CABINS.items()
    }


def ticket(row):
    return {**TRAINS[row["train"]], **dict(row)}


def allocate(db, row, now, ttl):
    """Offer a released seat to the oldest waiter within the releasing transaction."""
    key = tuple(row[k] for k in ("train", "day", "cabin", "seat"))
    dep = departure(TRAINS[row["train"]], row["day"])
    where = "train=? AND day=? AND cabin=? AND seat=? AND status='waiting'"
    if dep <= now:
        db.execute("UPDATE bookings SET status='expired' WHERE " + where, key)
        return
    db.execute(
        f"""UPDATE bookings SET status='held', expires=? WHERE ref=(
        SELECT ref FROM bookings WHERE {where} ORDER BY created,rowid LIMIT 1)""",
        (min(dep, now + ttl), *key),
    )


def expire(db, now, ttl):
    rows = db.execute(
        "SELECT * FROM bookings WHERE status='held' AND expires<=?", (now,)
    ).fetchall()
    for row in rows:
        db.execute("UPDATE bookings SET status='expired' WHERE ref=?", (row["ref"],))
        allocate(db, row, now, ttl)
    db.execute(
        "UPDATE bookings SET status='expired' WHERE status='waiting' AND expires<=?",
        (now,),
    )


def reserve(db, user, data, now, ttl):
    train, day, cabin, seat, key = (
        data.get(k) for k in ("train", "day", "cabin", "seat", "request_id")
    )
    require(
        isinstance(key, str) and re.fullmatch(r"[a-zA-Z0-9_-]{8,80}", key),
        "Invalid request ID",
    )
    require(type(data.get("waitlist", False)) is bool and type(seat) is int)
    prior = db.execute(
        "SELECT * FROM bookings WHERE username=? AND request_id=?", (user, key)
    ).fetchone()
    if prior:
        require(
            (train, day, cabin, seat, data.get("waitlist", False))
            == tuple(prior[k] for k in ("train", "day", "cabin", "seat", "queued")),
            "Request ID already used for another seat",
            409,
        )
        return ticket(prior)
    require(
        isinstance(train, str)
        and train in TRAINS
        and isinstance(cabin, str)
        and cabin in CABINS
    )
    require(type(seat) is int and 1 <= seat <= CABINS[cabin][0], "Invalid seat")
    check_day(day, now)
    dep = departure(TRAINS[train], day)
    require(dep > now, "Train already departed", 409)
    taken = db.execute(
        """SELECT username FROM bookings WHERE train=? AND day=? AND cabin=?
        AND seat=? AND status IN ('held','confirmed')""",
        (train, day, cabin, seat),
    ).fetchone()
    waiting = data.get("waitlist") is True
    if waiting:
        require(
            taken and taken[0] != user,
            "Seat free or already yours. Refresh availability.",
            409,
        )
    else:
        require(not taken, "Seat taken. Please choose another.", 409)
    count = db.execute(
        """SELECT count(*) FROM bookings WHERE username=? AND train=? AND day=?
        AND status IN ('held','waiting','confirmed')""",
        (user, train, day),
    ).fetchone()[0]
    require(count < 6, "Limit of six active reservations per train and day", 409)
    ref = secrets.token_hex(8).upper()
    try:
        db.execute(
            """INSERT INTO bookings
            (ref,username,request_id,train,day,cabin,seat,fare,status,expires,created,queued)
            VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                ref,
                user,
                key,
                train,
                day,
                cabin,
                seat,
                CABINS[cabin][1],
                "waiting" if waiting else "held",
                dep if waiting else min(now + ttl, dep),
                now,
                waiting,
            ),
        )
    except sqlite3.IntegrityError:
        raise Error(409, "Seat taken. Please choose another.")
    return ticket(db.execute("SELECT * FROM bookings WHERE ref=?", (ref,)).fetchone())


def check_day(day, now):
    require(isinstance(day, str) and re.fullmatch(r"\d{4}-\d{2}-\d{2}", day))
    today = datetime.fromtimestamp(now, IST).date()
    require(
        0 <= (date.fromisoformat(day) - today).days <= 90,
        "Choose today or the next 90 days",
    )


def change(db, user, action, data, now, ttl):
    ref = data.get("ref")
    require(isinstance(ref, str))
    row = db.execute(
        "SELECT * FROM bookings WHERE ref=? AND username=?", (ref, user)
    ).fetchone()
    require(row, "Booking not found", 404)
    state = row["status"]
    if action == "confirm":
        if state == "confirmed":
            return ticket(row)
        require(state == "held", f"Booking is {state}", 409)
        require(
            data.get("payment") in ("success", "decline"),
            "Choose a simulated payment result",
        )
        require(
            data["payment"] == "success",
            "Payment declined. Retry before your hold expires.",
            402,
        )
        db.execute(
            "UPDATE bookings SET status='confirmed',paid=? WHERE ref=?", (now, ref)
        )
    elif state != "cancelled":
        require(
            state in ("held", "confirmed", "waiting")
            and departure(TRAINS[row["train"]], row["day"]) > now,
            "Cancellation unavailable",
            409,
        )
        db.execute(
            "UPDATE bookings SET status='cancelled',refunded=? WHERE ref=?",
            (now if row["paid"] else None, ref),
        )
        if state != "waiting":
            allocate(db, row, now, ttl)
    return ticket(db.execute("SELECT * FROM bookings WHERE ref=?", (ref,)).fetchone())


class RequestLimits:
    """Sliding windows for one local server process. Expire idle keys on use."""

    def __init__(self):
        self.lock = threading.Lock()
        self.windows = {}
        self.next_cleanup = 0

    def check(self, key, limit):
        with self.lock:
            now = time.monotonic()
            if now >= self.next_cleanup:
                self.windows = {
                    k: q for k, q in self.windows.items() if q and q[-1] > now - 60
                }
                self.next_cleanup = now + 60
            times = self.windows.setdefault(key, deque())
            while times and times[0] <= now - 60:
                times.popleft()
            require(len(times) < limit, "Too many requests. Retry in one minute.", 429)
            times.append(now)


class Handler(BaseHTTPRequestHandler):
    def account(self, db, action, data):
        username, password = data.get("username"), data.get("password")
        require(
            isinstance(username, str) and re.fullmatch("[a-zA-Z0-9_]{3,32}", username),
            "Use 3–32 letters, digits or underscores",
        )
        username = username.lower()
        require(
            isinstance(password, str) and 10 <= len(password) <= 128,
            "Use 10–128 password characters",
        )
        self.server.limits.check(("auth", self.client_address[0]), 60)
        self.server.limits.check(("account", username), 10)
        row = db.execute("SELECT * FROM users WHERE username=?", (username,)).fetchone()
        salt = row["salt"] if row else secrets.token_bytes(16)
        digest = password_hash(password, salt)
        # Session creation and registration must succeed or fail together.
        db.execute("BEGIN IMMEDIATE")
        if action == "register":
            require(username != "admin", "Reserved username", 409)
            try:
                db.execute(
                    "INSERT INTO users VALUES(?,?,?,'passenger')",
                    (username, salt, digest),
                )
            except sqlite3.IntegrityError:
                raise Error(409, "Username already exists")
        else:
            require(
                row and hmac.compare_digest(digest, row["digest"]),
                "Invalid credentials",
                401,
            )
        token = secrets.token_hex(32)
        db.execute("DELETE FROM sessions WHERE expires<=?", (time.time(),))
        db.execute(
            "INSERT INTO sessions VALUES(?,?,?)",
            (hashlib.sha256(token.encode()).hexdigest(), username, time.time() + 86400),
        )
        self.cookie = f"sid={token}; HttpOnly; SameSite=Strict; Path=/; Max-Age=86400"
        return dict(username=username, role=row["role"] if row else "passenger")

    def api(self, db, action, data):
        if action in ("register", "login"):
            return self.account(db, action, data)
        cookies = SimpleCookie(self.headers.get("Cookie", ""))
        token = cookies["sid"].value if "sid" in cookies else ""
        digest = hashlib.sha256(token.encode()).hexdigest()
        if action == "logout":
            db.execute("DELETE FROM sessions WHERE digest=?", (digest,))
            self.cookie = "sid=; Path=/; Max-Age=0"
            return {}

        # Acquire the writer lock BEFORE reading time or checking the booking.
        write = action in ("hold", "cancel", "confirm")
        db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
        now = time.time()
        if not write and action != "info" and due(db, now):
            db.rollback()
            db.execute("BEGIN IMMEDIATE")
            now = time.time()
            write = True
        if write:
            expire(db, now, self.server.ttl)
        user = db.execute(
            """SELECT username,role FROM users JOIN sessions USING(username)
            WHERE sessions.digest=? AND expires>?""",
            (digest, now),
        ).fetchone()
        today = datetime.fromtimestamp(now, IST).date()
        if action == "info":
            return dict(
                user=dict(user) if user else None,
                today=str(today),
                now=now,
                routes=list(
                    dict.fromkeys(
                        (t["origin"], t["destination"]) for t in TRAINS.values()
                    )
                ),
            )
        if action == "search":
            day = data.get("day")
            check_day(day, now)
            return [
                dict(**t, cabins=available(db, k, day, now), day=day)
                for k, t in TRAINS.items()
                if t["origin"] == data.get("origin")
                and t["destination"] == data.get("destination")
                and departure(t, day) > now
            ]
        require(user, "Sign in first", 401)
        name = user["username"]
        if action in ("history", "admin"):
            admin = action == "admin"
            require(not admin or user["role"] == "admin", "Administrator only", 403)
            rows = db.execute(
                """SELECT * FROM bookings WHERE username=? OR ? ORDER BY created DESC""",
                (name, admin),
            )
            results = []
            for row in rows:
                item = ticket(row)
                if item["status"] == "held" and item["expires"] <= now:
                    item["status"] = "expired"
                results.append(item)
            return results
        if action in ("hold", "confirm", "cancel"):
            self.server.limits.check(("booking", name), 120)
        if action == "hold":
            return reserve(db, name, data, now, self.server.ttl)
        return change(db, name, action, data, now, self.server.ttl)

    def handle_request(self):
        self.cookie = None
        host = self.headers.get("Host", "").lower()
        require(
            host
            in {
                f"127.0.0.1:{self.server.server_port}",
                f"localhost:{self.server.server_port}",
            }
            or (self.server.server_port == 80 and host in {"localhost", "127.0.0.1"}),
            "Unexpected host",
            403,
        )
        if self.command == "POST":
            require(
                self.headers.get("Origin", "http://" + host) == "http://" + host,
                "Unexpected origin",
                403,
            )
        url = urlsplit(self.path)
        action = url.path.removeprefix("/api/")
        if self.command == "GET":
            files = {
                "/": ("index.html", "text/html"),
                "/app.js": ("app.js", "text/javascript"),
                "/style.css": ("style.css", "text/css"),
            }
            if url.path in files:
                file, mime = files[url.path]
                return self.reply(200, (ROOT / file).read_bytes(), mime)
            require(
                action in ("info", "search", "history", "admin"),
                "Unknown endpoint",
                404,
            )
            data = dict(parse_qsl(url.query))
        else:
            require(
                action in ("register", "login", "logout", "hold", "confirm", "cancel"),
                "Unknown endpoint",
                404,
            )
            require(
                self.headers.get_content_type() == "application/json",
                "JSON required",
                415,
            )
            size = int(self.headers.get("Content-Length", "0"))
            require(0 < size <= 4096, "Invalid body size", 413)
            data = json.loads(self.rfile.read(size))
            require(type(data) is dict)
        with closing(connect(self.server.path)) as db, db:
            result = self.api(db, action, data)
        self.reply(200, json.dumps(result).encode())

    def reply(self, status, body, mime="application/json"):
        self.send_response(status)
        self.send_header("Content-Type", mime + "; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        if status == 429:
            self.send_header("Retry-After", "60")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'self'; frame-ancestors 'none'; base-uri 'none'",
        )
        self.send_header("Content-Length", str(len(body)))
        if self.cookie:
            self.send_header("Set-Cookie", self.cookie)
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        try:
            return self.handle_request()
        except (BrokenPipeError, ConnectionResetError):
            return
        except Error as exc:
            status, msg = exc.status, str(exc)
        except (ValueError, RecursionError):
            status, msg = 400, "Invalid date or JSON"
        except sqlite3.DatabaseError:
            status, msg = 503, "Database unavailable. Retry with the same request ID."
        self.reply(status, json.dumps(dict(error=msg)).encode())

    do_POST = do_GET


def due(db, now):
    return db.execute(
        """SELECT 1 FROM bookings WHERE status IN ('held','waiting')
                    AND expires<=? LIMIT 1""",
        (now,),
    ).fetchone()


def sweep(db, ttl):
    if due(db, time.time()):
        db.execute("BEGIN IMMEDIATE")
        expire(db, time.time(), ttl)
        db.commit()


class Server(ThreadingHTTPServer):
    last_check = 0

    def service_actions(self):
        if time.monotonic() - self.last_check < 1:
            return
        self.last_check = time.monotonic()
        try:
            with closing(connect(self.path)) as db:
                db.execute("PRAGMA busy_timeout=50")
                sweep(db, self.ttl)
        except sqlite3.OperationalError:
            # A competing writer can finish first. Check again next tick.
            pass

    request_queue_size = 128

    def __init__(self, path, port=8000, ttl=180):
        initialize(path)
        self.limits = RequestLimits()
        self.path, self.ttl = path, ttl
        super().__init__(("127.0.0.1", port), Handler)


if __name__ == "__main__":
    with Server(ROOT / "railwire-v2.db", int(os.getenv("PORT", "8000"))) as server:
        print(f"Railwire running at http://127.0.0.1:{server.server_port}", flush=True)
        server.serve_forever()

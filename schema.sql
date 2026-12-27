PRAGMA journal_mode=WAL;
CREATE TABLE IF NOT EXISTS users(
 username TEXT PRIMARY KEY, salt BLOB NOT NULL, digest BLOB NOT NULL,
 role TEXT NOT NULL CHECK(role IN ('admin','passenger'))
);
CREATE TABLE IF NOT EXISTS sessions(
 digest TEXT PRIMARY KEY, username TEXT REFERENCES users, expires REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS bookings(
 ref TEXT PRIMARY KEY, username TEXT NOT NULL REFERENCES users,
 request_id TEXT NOT NULL, train TEXT NOT NULL, day TEXT NOT NULL,
 cabin TEXT NOT NULL, seat INTEGER NOT NULL, fare INTEGER NOT NULL,
 status TEXT NOT NULL CHECK(status IN ('held','confirmed','expired','cancelled','waiting')),
 expires REAL NOT NULL, created REAL NOT NULL, paid REAL, refunded REAL, queued INTEGER NOT NULL DEFAULT 0,
 UNIQUE(username,request_id)
);
CREATE UNIQUE INDEX IF NOT EXISTS occupied ON bookings(train,day,cabin,seat)
 WHERE status IN ('held','confirmed');
CREATE INDEX IF NOT EXISTS deadlines ON bookings(expires) WHERE status IN ('held','waiting');
CREATE INDEX IF NOT EXISTS history ON bookings(username,created);
CREATE UNIQUE INDEX IF NOT EXISTS one_waiter ON bookings(username,train,day,cabin,seat)
 WHERE status='waiting';
CREATE INDEX IF NOT EXISTS queue ON bookings(train,day,cabin,seat,created)
 WHERE status='waiting';

# Railwire evaluation guide

Run these from a fresh checkout with Python 3.11 or 3.12. Each command creates isolated data and cleans up after itself. No running app or administrator password is needed.

```sh
python -m unittest -v
python stress.py
python compare.py
```

| Criterion | Weight | How to verify |
| --- | ---: | --- |
| Booking correctness and inventory | 25% | [Integration tests](test_railwire.py) fill a 16-seat coach, confirm every reference and recover exactly seats 1–16. Waitlist tests check queue order, expiry, withdrawal and attempts to jump the queue. |
| Concurrency and performance | 20% | [Stress output](stress-results.txt) records 25 rounds of 20 simultaneous HTTP clients targeting the same seat. Each round must yield one winner, 19 conflicts and a full inventory after cancellation. |
| Testing and verification | 20% | [Captured results](evidence.txt) show all 19 test names. The [README](README.md#verify-the-submission) maps the five required evidence scenarios to their assertions. |
| Reliability and failures | 15% | The lost-response test closes the connection before sending a committed confirmation. It compares the recovered history record to the retry, including its payment time. SQLite triggers separately abort payment and session creation to verify rollback. |
| Security and authorization | 10% | Test anonymous access, cross-account access, admin-only history, logout, expired sessions, foreign origins, and throttling. The [API contract](API.md) documents limits and error codes. |
| Architecture and code quality | 10% | Review the [data model](schema.sql), [server transaction boundaries](server.py), [browser client](app.js), and [architecture notes](README.md#architecture-and-database). |

## Why the transaction covers the whole booking

A held seat blocks other users until payment, release or expiry. Payment keeps the seat occupied. Cancellation or expiry gives it to the first waiter in the same transaction. If nobody is waiting, it becomes available. Waiting passengers have no claim on inventory until promotion. Expired and cancelled references remain in history and cannot be confirmed again.

The partial unique index enforces one active owner per train, date, class and seat. An independent constraint enforces one reservation per user and request ID. Together these cover two distinct races, competing passengers and a passenger retrying after a lost response.

## Comparing two concurrency strategies

[compare.py](compare.py) isolates one seat, with 12 independent SQLite connections starting at a barrier. It alternates strategy order across ten rounds each. Every round must have one successful claimant matching the stored owner. See [measured results](comparison.txt).

- **Lock then check** obtains the writer lock before reading the seat. Railwire uses this approach because expiration, queue order, account limits, and the new booking must agree at commit time.
- **Conditional update** changes the owner only if the seat is unclaimed. Affected row count identifies the winner. This suits a single-row inventory claim. Adding a queue and account limits would require coordinating more rows.

This microbenchmark measures local SQL claim time. The separate HTTP stress run exercises the application. Neither run estimates production capacity. SQLite serializes writers, and results depend on the machine.

## Demo boundaries

Services, fares, payments and refunds are simulated. Availability uses polling every three seconds in the seat picker and five seconds on results and trips. The administrator can inspect all bookings. Only the owner can pay or cancel. The rate limiter runs in one process. Use the documented loopback address and synthetic accounts.

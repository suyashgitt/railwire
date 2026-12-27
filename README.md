# Railwire

A local railway reservation app for the METIS IIT Gandhinagar winter project. Select a dated service, hold a numbered seat, simulate payment and manage the trip by reference. All 36 daily services, fares and payments are fictional.

[Evaluation guide](VERIFICATION.md) · [API](API.md) · [19 integration tests](evidence.txt) · [500-request stress run](stress-results.txt)

## Run locally

Use Python 3.11 or 3.12 with SQLite and OpenSSL scrypt support. No package installation, network services or API keys are required. From the source directory run

```sh
python server.py
```

Open http://127.0.0.1:8000 in a recent browser. On macOS or Linux use `python3` if needed. Set the PORT environment variable to change the port. Stop with Ctrl+C. The first launch creates railwire-v2.db beside the server. Keep it private and outside source control.

**Two-minute demo**

1. Leave tomorrow's Ahmedabad → Mumbai route selected. Choose Sleeper, create a passenger account and pick seat 1. Usernames have 3–32 letters, digits or underscores. Use a unique demo password of 10–128 characters.
2. Open a private window under a second account. Search the same route, date and service. Seat 1 is unavailable. Results and trips refresh every five seconds. The seat map refreshes every three seconds.
3. In the first window simulate a decline. Close the payment panel and resume through My trips. Pay before the three-minute deadline and check the reference.
4. Cancel the ticket in My trips and check the simulated refund. The second account can now reserve seat 1. Leave that hold unpaid to observe expiry.
5. For read-only oversight across passengers, set RAIL_ADMIN_PASSWORD to a private 10–128 character value before starting the server. For example, in PowerShell run `$env:RAIL_ADMIN_PASSWORD = Read-Host "Choose a local demo admin password"` then start the server. Sign in as admin and choose All bookings. This creates the admin account once. Changing the variable later does not reset its password. Registration always creates passengers.

## Verify the submission

```sh
python -m unittest -v
```

Tests create a temporary database and an HTTP server on a free loopback port. They use real sessions and independent HTTP connections. See [captured output](evidence.txt), [test source](test_railwire.py), [API contract](API.md) and [SQL schema](schema.sql).

| Required evidence | Test | Asserted outcome |
| --- | --- | --- |
| Same seat | same_seat_twenty_passengers | A barrier starts 20 clients together. One hold wins and 19 get 409. Only its owner can confirm. |
| Expiry | expiry_and_reallocation | A shortened 350 ms hold lapses. A second user gets the seat and the old reference cannot confirm. |
| Duplicate confirmation | duplicate_payment_and_decline | After a decline, 16 concurrent retries return the same payment time and reference. History contains one row. |
| Inventory release | cancel_and_refund_once | The seat becomes available. Repeating cancellation preserves the refund and the new owner's hold. |
| Authorization | authorization | Anonymous history returns 401, passenger administration returns 403 and cross-account cancellation returns 404. Admin access ends at logout. |

Additional cases exercise a confirmation racing cancellation, a SQLite trigger aborting payment mid-write, replay after a server restart, and invalid inputs including client fare tampering. The restart test retains the database and discards the original result for retry purposes. A separate test closes the HTTP connection after a payment commits and verifies that a retry returns the original payment.

## Architecture and database

The browser uses HTML, CSS and JavaScript served by a threaded Python HTTP server. Each request opens a separate SQLite connection. The timetable and capacities are constants in server.py. Each service has 16 Sleeper, 12 AC 3 Tier and 8 AC 2 Tier seats. Availability is derived from occupied seats, so there is no separate counter to drift.

- Users store a salted scrypt password digest and role. Sessions store the SHA-256 digest of a random cookie and a 24-hour deadline. The cookie uses HttpOnly and SameSite Strict.
- Bookings store an immutable reference, owner, request ID, dated train, cabin, seat, server fare, state and payment/refund times. One booking covers one passenger and one direct journey.
- Each mutation acquires SQLite's writer lock with BEGIN IMMEDIATE before sampling time. It expires stale holds, checks ownership and state, and commits before replying. A partial unique index on train, date, class and seat covers held and confirmed rows. WAL allows readers to see consistent snapshots while SQLite serializes writers.
- Search and history treat elapsed holds as expired immediately, even while the server is idle. A background sweep and booking transactions persist expiry and promote the next waiter. Holds end at departure or after 180 seconds, whichever comes first. Confirmed tickets can be cancelled before departure. Expired and cancelled rows remain in history.
- A unique per-user request ID makes hold retries safe. Confirmation and cancellation use the reference itself. Payment and refund are timestamps on the booking, changed in the same transaction as its status. A failed transaction rolls back. After an uncertain response, check history or retry the same operation.

This is a loopback demo with a single database writer. It trades horizontal write throughput for straightforward atomicity. It has no external payment gateway, live railway feed, TLS termination or public deployment hardening. Use synthetic accounts only.

## Try automatic allocation

Use two separate browser profiles. Hold a green seat in one. In the other, click the same amber seat and accept the waitlist prompt. Keep **My trips** open. Release the first hold or let it expire. The oldest waiting passenger gets a new payment window of up to three minutes. Select **Resume payment** and confirm. A passenger who misses the window loses the hold and the next waiter gets a turn. No passenger is automatically charged.

The database transaction that releases a seat also allocates it to the oldest waiter, ordered by creation time and then row ID. A waiting row occupies no inventory. Each account can have up to six active requests per train per day, including waiting, held and confirmed seats. Confirmed tickets have a print view labelled for demonstration only.

## Stress test

Run `python stress.py` to reproduce the [local benchmark](stress-results.txt). It starts an isolated HTTP server and releases 20 clients together for each of 25 rounds. Every round targets the same numbered seat. It confirms the winner, checks the occupied inventory, cancels, and verifies all 16 seats are available again. It checks SQLite integrity and the paid and refunded rows at the end. Latencies depend on hardware and load. They include local HTTP and database work, excluding account creation.

The [integration suite](test_railwire.py) also tests queue order, withdrawal, automatic expiry without a client refresh, and simultaneous requests at the per-account limit.

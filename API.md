# Railwire HTTP API

Base URL `http://127.0.0.1:8000/api`. GET takes query parameters. POST requires an application/json object up to 4096 bytes. Keep the sid cookie sent by register or login. Success returns 200 JSON. Dates use YYYY-MM-DD in India Standard Time. Timestamps are Unix seconds. Fares are integer rupees.

| Method and path | Input | Result |
| --- | --- | --- |
| GET /info | None | today, now, routes as station pairs and user or null |
| GET /search | origin, destination, day | Upcoming matching services, departure and arrival, overnight flag, hours and cabins with fare, capacity and free seat numbers. Today through 90 days ahead. |
| POST /register | username, password | Passenger username and role, signed in |
| POST /login | username, password | Username and role, signed in |
| POST /logout | {} | Empty object, invalidates this session |
| POST /hold | train (string), day, cabin, seat (integer), request_id | Owner's booking. Use a fresh 8–80 character ID of letters, digits, underscore or hyphen. Repeat the same payload on timeout. |
| POST /confirm | ref, payment ("success" or "decline") | Owner's confirmed booking. Decline leaves the hold available for retry until expiry. |
| POST /cancel | ref | Owner's cancelled booking. Releases a hold or simulates a full refund for a paid ticket. |
| GET /history | Session | Own bookings, newest first |
| GET /admin | Admin session | All bookings, newest first. No permission to change another passenger's reservation. |

A booking includes ref, username, request_id, train, day, cabin, seat, fare, status, created, expires, paid, refunded and service details. paid and refunded are null until recorded. Status is held, confirmed, expired or cancelled. expires applies only to a hold.

## Example

In an authenticated browser on the app, use the following in the developer console on a fresh demo database. It reserves and confirms one simulated ticket.

```js
const post = async (path, body) => {
  const r = await fetch('/api/' + path, {
    method: 'POST', headers: {'Content-Type':'application/json'},
    body: JSON.stringify(body)
  })
  const result = await r.json()
  if (!r.ok) throw Error(result.error)
  return result
}
const { today } = await (await fetch('/api/info')).json()
const day = new Date(Date.parse(today)+86400000).toISOString().slice(0,10)
const request = {train:'12001', day, cabin:'Sleeper', seat:1, request_id:crypto.randomUUID()}
const { ref } = await post('hold', request)
await post('confirm', {ref, payment:'success'})
```

Errors return an object such as `{"error":"Booking not found"}`. Codes include 400 invalid input, 401 login required or invalid credentials, 402 simulated decline, 403 admin required, 404 missing or other owner's reference, 409 unavailable seat, invalid transition or conflicting replay, 413 invalid body size, 415 unsupported content type and 503 database error. On 503 retry with the original ID or reference. After cancellation an old confirmation returns 409 and cannot revive the booking.

## Waiting for a specific seat

Send the same hold fields with an additional boolean `waitlist` set to true and a new request_id. The seat must be occupied by someone else. A successful request returns status `waiting` with queued equal to 1. This flag persists after promotion. The same user cannot queue twice for the same seat. A replay must preserve the original waitlist flag and seat details.

Poll GET /history to see promotion to held. While waiting, expires is the scheduled departure. After promotion, expires becomes the payment deadline. POST /cancel withdraws a waiting request. POST /confirm requires an allocated hold or an already confirmed reference. Each passenger may have six waiting, held or confirmed requests combined per train and day. The seventh receives 409.

## Request limits and local browser access

Use the loopback URL in the setup guide. The server accepts Host values for 127.0.0.1 and localhost on its listening port and rejects foreign browser origins on POST. Command-line clients may omit Origin. A rejected Host or Origin returns 403.

Each sliding 60-second window allows 60 validly formatted sign-in and registration attempts per client IP, with a further limit of ten per normalized username. Authenticated hold, confirm and cancel calls share a budget of 120 per account. Retries count. A throttled request receives 429 with a Retry-After header of 60 seconds. Check history, then reuse the original request ID or reference. Budgets live in memory and reset on server restart.

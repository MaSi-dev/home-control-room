# Web API

The contract between the backend and the web app. The lead developer changes it first, then
the code follows. The backend also creates an exact description in the OpenAPI format,
`docs/openapi.json`. The web app takes its TypeScript types from that file.

## General

- All paths start with `/api`. Requests and answers are JSON. Unknown fields in a request are
  an error.
- Times are UTC in ISO 8601: `"2030-01-01T12:00:00Z"`. Numbers are numbers, not text.
- Lists with pages take `limit` (1 to 200, normally 50) and `before` (the `next` value of the
  last answer) and return `{"items": [...], "next": "..." | null}`, newest first.
- Every answer has `Cache-Control: no-store`.
- The API never returns sensor names, Bluetooth addresses, password hashes or session tokens.

### Errors

```json
{"error": {"code": "last_admin", "message": "The last active admin cannot be changed."}}
```

The web app translates `code`. `message` is English and only for developers.

| Status | `code` |
|---|---|
| 400 | `bad_request` |
| 401 | `not_logged_in`, `wrong_login` |
| 403 | `forbidden`, `csrf`, `password_change_required` |
| 404 | `not_found` |
| 409 | `username_taken`, `last_admin`, `conflict` |
| 422 | `invalid`, with `"fields": {"password": "too_short"}` |
| 429 | `too_many_attempts`, with the header `Retry-After` |
| 503 | `unavailable`: the database does not answer |

### Login and safety

- The session is a random token in the cookie `__Host-hcr_session`: `Secure`, `HttpOnly`,
  `SameSite=Strict`, `Path=/`. The database stores only its SHA-256 hash. A session ends after
  7 days without use and after 30 days at the latest.
- Every request that changes something needs the header `X-CSRF-Token` with the value from the
  session, and its `Origin` must be our own. `POST /api/session` has no token yet and needs
  only the right `Origin`.
- A user with `must_change_password` can only use `/api/session` and `/api/me/password`.

## Roles

| | resident | admin |
|---|---|---|
| See rooms, charts and tickets | yes | yes |
| Handle tickets | yes | yes |
| Change own password | yes | yes |
| Manage users | no | yes |
| Change the humidity limits of a room | no | yes |
| Read the audit log | no | yes |

## Session and own account

| Request | Body | Answer |
|---|---|---|
| `POST /api/session` | `{"username", "password"}` | 200 Session, sets the cookie |
| `GET /api/session` | | 200 Session, or 401 |
| `DELETE /api/session` | | 204, deletes the cookie |
| `PUT /api/me/password` | `{"current_password", "new_password"}` | 200 Session. All other sessions of the user end |

```json
{
  "user": {"id": 1, "username": "alex", "display_name": "Alex", "role": "admin", "must_change_password": false},
  "csrf_token": "..."
}
```

`wrong_login` is the answer to an unknown user, a wrong password and an inactive user, and
takes equally long. Passwords have 12 to 128 characters.

Limits for failed logins, counted in the database: 5 in 15 minutes for the same user name and
network address, 20 in 15 minutes for the same address, and 50 in 15 minutes for the same user
name.

## Rooms and readings

`GET /api/rooms` returns all rooms, sorted by name:

```json
{
  "items": [
    {
      "id": 1,
      "name": "living_room",
      "status": "ok",
      "latest": {"measured_at": "2030-01-01T12:00:00Z", "temperature": 21.5, "humidity": 45.0, "battery": 87, "rssi": -66},
      "limits": {"open_above": 65.0, "close_below": 60.0, "minutes": 30},
      "open_ticket": {"id": 7, "number": "INC-000007"}
    }
  ],
  "server_time": "2030-01-01T12:00:30Z"
}
```

| `status` | Meaning |
|---|---|
| `ok` | the latest reading is less than 10 minutes old |
| `silent` | the latest reading is older |
| `suspicious` | in the last 10 minutes, readings were rejected because they may be false (part 4) |

`open_ticket` is `null` without an open ticket. `limits` and `open_ticket` arrive with part 5.
Until then, `limits` has the default values and `open_ticket` is `null`.

`GET /api/rooms/{id}/history?range=24h|7d|30d`:

```json
{
  "range": "24h",
  "from": "2029-12-31T12:00:00Z",
  "to": "2030-01-01T12:00:00Z",
  "step_seconds": 300,
  "points": [
    {"time": "2029-12-31T12:00:00Z", "temperature": 21.4, "temperature_min": 21.3, "temperature_max": 21.5,
     "humidity": 45.1, "humidity_min": 44.8, "humidity_max": 45.3}
  ]
}
```

A point is the average of one step: 5 minutes for `24h` (288 points), 30 minutes for `7d` (336)
and 2 hours for `30d` (360). `time` is the start of the step. Steps without readings are left
out, so the chart must show a gap.

`PUT /api/rooms/{id}/limits` (admin, part 5) with
`{"open_above": 65, "close_below": 60, "minutes": 30}` returns the room. Rules:
`30 <= close_below < open_above <= 95`, `5 <= minutes <= 240`.

## Users (admin)

| Request | Body | Answer |
|---|---|---|
| `GET /api/users` | | `{"items": [User]}` |
| `POST /api/users` | `{"username", "display_name", "role", "password"}` | 201 User. The password is temporary: `must_change_password` is true |
| `PATCH /api/users/{id}` | any of `display_name`, `role`, `active` | 200 User |
| `PUT /api/users/{id}/password` | `{"password"}` | 204. Temporary password. All sessions of the user end |

```json
{"id": 2, "username": "sam", "display_name": "Sam", "role": "resident", "active": true,
 "must_change_password": true, "created_at": "2030-01-01T12:00:00Z", "last_login_at": null}
```

- `username`: 3 to 32 characters from `a-z 0-9 . _ -`, stored in lower case, cannot be changed.
  `display_name`: 1 to 60 characters.
- Users are never deleted, because tickets and the audit log refer to them. They are set to
  inactive. This ends their sessions at once, and so does a new role.
- There is always at least one active admin (`last_admin`).

`GET /api/people` (both roles) returns `{"items": [{"id", "display_name"}]}` with the active users,
to choose an assignee.

## Tickets (part 5, both roles)

| Request | Body | Answer |
|---|---|---|
| `GET /api/tickets?state=open\|closed\|all` | | a page of Tickets. Normally `open` |
| `GET /api/tickets/{id}` | | Ticket with `history` |
| `PATCH /api/tickets/{id}` | `{"version", ...}` and any of `status`, `priority`, `assignee_id` | Ticket with `history` |
| `POST /api/tickets/{id}/comments` | `{"text"}` | 201 Ticket with `history` |

```json
{
  "id": 7,
  "number": "INC-000007",
  "kind": "humidity",
  "room": {"id": 3, "name": "bathroom"},
  "status": "new",
  "priority": "medium",
  "assignee": null,
  "opened_at": "2030-01-01T12:00:00Z",
  "due_at": "2030-01-02T12:00:00Z",
  "overdue": false,
  "closed_at": null,
  "version": 1,
  "details": {"open_above": 65.0, "close_below": 60.0, "minutes": 30, "highest_humidity": 71.2},
  "history": [
    {"id": 1, "time": "2030-01-01T12:00:00Z", "actor": null, "kind": "opened", "changes": {}, "text": null},
    {"id": 2, "time": "2030-01-01T12:05:00Z", "actor": {"id": 1, "display_name": "Alex"}, "kind": "changed",
     "changes": {"status": ["new", "in_progress"], "assignee": [null, "Alex"]}, "text": null},
    {"id": 3, "time": "2030-01-01T12:06:00Z", "actor": {"id": 1, "display_name": "Alex"}, "kind": "comment",
     "changes": {}, "text": "Window is open now."}
  ]
}
```

- `status`: `new`, `in_progress`, `on_hold`, `closed`. All changes are allowed, but a closed
  ticket can only get comments.
- `priority` and target time after the opening: `critical` 4 hours, `high` 8 hours, `medium` 24
  hours, `low` 72 hours. A new ticket has `medium`. A new priority changes `due_at`.
- `actor` is `null` for the system. `history` is sorted from old to new. Its `kind` is `opened`,
  `changed`, `comment` or `closed`.
- `version` goes up with each change. If it is not the current one, the answer is 409
  `conflict`, so that two people do not overwrite each other.
- A comment has 1 to 2000 characters and is plain text. The web app must never show it as HTML.
- A room has at most one open ticket. The database enforces this.

## Audit log (admin)

`GET /api/audit-log` returns a page of:

```json
{"id": 12, "time": "2030-01-01T12:05:00Z", "actor": {"id": 1, "display_name": "Alex"},
 "action": "user.created", "target": "user:2", "details": {"username": "sam", "role": "resident"}}
```

`actor` is `null` for the system or the command line. Actions: `login.succeeded`,
`login.failed`, `logout`, `password.changed`, `password.reset`, `user.created`, `user.changed`,
`room.limits_changed`, `ticket.opened`, `ticket.changed`, `ticket.commented`, `ticket.closed`.
Details never contain passwords, tokens, network addresses or the text of comments. A failed
login stores the user name only if this user exists.

## Other

`GET /api/health` needs no login and returns `{"status": "ok"}`, or 503 if the database does not
answer. All other paths outside `/api` belong to the web app.

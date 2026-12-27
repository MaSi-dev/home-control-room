# Web API

The contract between the backend and the web app. The lead developer changes it first, then
the code follows. The backend also creates an exact description in the OpenAPI format,
`docs/openapi.json`. The types in `web/src/api/types.ts` are written by hand and must match it.

## General

- The server is only reachable with HTTPS, at the one name in `HCR_HOSTNAME`, see
  [decision 0010](decisions/0010-https.md). All paths start with `/api`. Requests and answers are JSON. Unknown fields in a request are
  an error.
- Times are UTC in ISO 8601: `"2030-01-01T12:00:00Z"`. Numbers are numbers, not text.
- Lists with pages take `limit` (1 to 200, normally 50) and `before` (the `next` value of the
  last answer) and return `{"items": [...], "next": "..." | null}`, newest first.
- Every answer has `Cache-Control: no-store`.
- "Now" is always the time of the server, so a wrong clock on the phone does not matter.
- The API never returns sensor names, Bluetooth addresses, password hashes or session tokens.

### Errors

```json
{"error": {"code": "last_admin", "message": "The last active admin cannot be changed."}}
```

The web app translates `code`. `message` is English and only for developers.

The codes in `fields` are `required`, `too_short`, `too_long` and `invalid`. An unknown field is
`invalid`. This is also the format for wrong or unknown parameters in the address, for example
`range`.

| Status | `code` |
|---|---|
| 400 | `bad_request`: not a JSON object, more than 64 kB, or a wrong `Host` |
| 401 | `not_logged_in`, `wrong_login` |
| 403 | `forbidden`, `csrf`, `password_change_required` |
| 404 | `not_found`, also for a method that the path does not have |
| 409 | `username_taken`, `last_admin`, `conflict`, `room_has_open_ticket` |
| 422 | `invalid`, with `"fields": {"password": "too_short"}` |
| 429 | `too_many_attempts`, with the header `Retry-After` in whole seconds |
| 503 | `unavailable`: the database does not answer, or too many logins are waiting, also from the same browser or address |
| 500 | `unavailable`: an error in the program. The log says where |

### Login and safety

- The session is a random token in the cookie `__Host-hcr_session`: `Secure`, `HttpOnly`,
  `SameSite=Strict`, `Path=/`. The database stores only its SHA-256 hash. A session ends after
  7 days without use and after 30 days at the latest.
- After a login, the browser also has the cookie `__Host-hcr_device`, a random token with the same
  attributes. It stays for 180 days after the last login, also after a logout. It gives no rights
  and only decides which [limit for failed logins](#limits-for-failed-logins) counts. The database
  stores only its hash.
- Every request that changes something needs the header `X-CSRF-Token` with the value from the
  session, and its `Origin` must be our own. `POST /api/session` has no token yet and needs
  only the right `Origin`. Both problems are 403 `csrf`.
- Every `POST /api/session` with the right `Origin` first ends the session of the cookie that came with
  it, whatever the answer is. If the login is refused, the answer also deletes the cookie. So after a
  failed login, nobody is logged in in this browser. Only without a database, the old session stays in
  it, but the browser forgets the cookie.
- Every request must use one of our own names in `Host`. This stops other websites that point
  their name to this server.
- Every change checks the session and the role again when it is saved, in one transaction with the
  change. So a session that ended in the meantime changes nothing.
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

### The first admin

There is no default user and no default password. The first admin is created on the Pi:

```sh
deploy/server.sh create-admin
```

It asks for the user name, the display name and twice for the password, without showing it. The
password is never a command line argument. With an active admin in the database, the command
stops. If all admins forgot their passwords, `deploy/server.sh reset-password USERNAME` asks for
a temporary one. Both are in the audit log with `actor: null`.

## Session and own account

| Request | Body | Answer |
|---|---|---|
| `POST /api/session` | `{"username", "password"}` | 200 Session, sets both cookies. A refusal deletes the one of the session |
| `GET /api/session` | | 200 Session, or 401 |
| `DELETE /api/session` | | 204, deletes the cookie of the session |
| `PUT /api/me/password` | `{"current_password", "new_password"}` | 200 Session with new cookies and a new CSRF token. All other sessions of the user end, and their browsers are no longer known |

```json
{
  "user": {"id": 1, "username": "alex", "display_name": "Alex", "role": "admin", "must_change_password": false},
  "csrf_token": "..."
}
```

`wrong_login` is the answer to an unknown user, a wrong password and an inactive user, and
takes equally long. A wrong `current_password` is also 401 `wrong_login`, and it counts as a
failed login. Passwords have 12 to 128 characters. If `new_password` is the same as the current
one, the answer is 422, and the code of the field `new_password` is `invalid`.

### Limits for failed logins

They are counted in the database for 15 minutes. After that many, even the right password is refused
until `Retry-After`.

| Who | Failed logins in 15 minutes |
|---|---|
| A known browser: this user has logged in with it before | 10 for this browser and user. Nothing else counts, and it counts for nobody else |
| Everyone else | 5 for the same user name and network address, 20 for the same address, 50 for the same user name |

- A browser is known by its cookie `__Host-hcr_device`. Several users of one browser can be known,
  each with an own limit. A cookie that is unknown, expired or only known for other users counts as
  no cookie, and the answer does not say so.
- Each user has at most 20 known browsers. The one with the oldest login is forgotten first. The order
  of the logins counts, not the clock.
- A new own password keeps only this browser known, with a new token. A reset by an admin or on the
  command line, and becoming inactive, forget all browsers of the user. A forgotten cookie never becomes
  known again for this user, also not in a browser that others still use. That browser gets a new
  cookie at the next login of this user.
- `PUT /api/me/password` always needs a session, which has its own counter there: 10 wrong passwords in
  15 minutes, with or without the other cookie.
- Only a few passwords are checked at the same time, and the others wait. One known browser has 2
  places for logins and 2 for changing the password, an address 6, and all unknown browsers together 10
  of 14. More are refused at once with 503.
- The addresses are deleted when they no longer count. They come from the proxy in front of the API. For
  IPv6, the whole /64 network counts as one address, because one device can use all addresses in it.

The reasons are in [decision 0007](decisions/0007-login-limit.md).

## Rooms and readings

`GET /api/rooms` returns all rooms, sorted by name:

```json
{
  "items": [
    {
      "id": 1,
      "name": "living_room",
      "status": "ok",
      "had_sensor": true,
      "latest": {"measured_at": "2030-01-01T12:00:00Z", "temperature": 21.5, "humidity": 45.0, "battery": 87, "rssi": -66},
      "climate": {"dew_point": 9.1, "absolute_humidity": 8.5, "known_hours": 24, "damp_hours": 0, "surface_humidity": 61, "mould_risk": "low"},
      "heating": {"measured_at": "2030-01-01T12:00:00Z", "temperature": 22.1, "target_temperature": 21.0, "valve_position": 35, "status": "ok"},
      "lights": [
        {"name": "Ceiling", "measured_at": "2030-01-01T12:00:00Z", "reachable": true, "on": true, "brightness": 60, "status": "ok"}
      ],
      "limits": {"open_above": 65.0, "close_below": 60.0, "minutes": 30},
      "open_ticket": {"id": 7, "number": "INC-000007"}
    }
  ],
  "server_time": "2030-01-01T12:00:30Z"
}
```

The first of these that is true is the `status`:

| `status` | Meaning |
|---|---|
| `suspicious` | in the last 10 minutes, readings were rejected because they may be false: another device used the name of the sensor, or the values jumped too far |
| `no_data` | there is no reading at all. `latest` is `null` |
| `silent` | the latest reading is 10 minutes old or older |
| `ok` | everything else |

`latest` is always the latest accepted reading, however old. Readings more than 5 minutes in the
future come from a clock that was wrong. They are not shown here or in the charts, and
[never count](#when-tickets-open-and-close) later. Rejections from the future are not stored. A room
appears with its first message. If this message is about rejected readings, the room is
`suspicious` and `latest` is `null`.

`had_sensor` is `true` as soon as a sensor has sent a reading for this room, or a collector has rejected one.
If somebody changes the limits of the room in the same moment, this can take a minute. It stays `true`, also
after the old readings are deleted.

`limits` are the current [humidity limits](#when-tickets-open-and-close) of the room. A new room has
those of the example. `open_ticket` is `null` without an open ticket.

`climate` is calculated by the server, and the web app only shows it. The formulas and their limits are in
[decision 0011](decisions/0011-mould-risk.md).

- `dew_point` in °C and `absolute_humidity` in g/m³ belong to `latest`, however old it is. Both are `null`
  without a reading. Air with a humidity of 0 % has no `dew_point` either.
- The others are about the 24 hours before `server_time`. Later readings never count for them, also if
  `latest` is one. `known_hours` is the number of these hours with a reading.
- `surface_humidity` is an **estimate** of the humidity directly at a cold spot of the wall, in whole %. It is
  an average, in which each hour counts the same. `damp_hours` is the number of hours in which it was 80 % or
  more.
- `mould_risk` is `high` from 80 % or 12 damp hours on, `medium` from 70 % or 6 damp hours on, and otherwise
  `low`.
- These three are `null` if `known_hours` is below 12. All four are `null` while the sensor is not `ok`, or if
  the newest reading that counts is 10 minutes old or older.
- This value never opens a ticket, and is not in the audit log.

`heating` is what the thermostats of the room report, or `null` if there are none. This API cannot change
them.

- `temperature` and `target_temperature` are in °C. The first one is measured at the thermostat, so it can be
  different from the one in `latest`. It never replaces it. The target is from 5 to 30, or `null` if it is
  not known.
- `valve_position` is from 0 (closed) to 100 % (open). With several thermostats, it is the highest one. It is
  `null` if no thermostat has reported it.
- `status` is `silent` if `measured_at` is 10 minutes old or older. Otherwise it is `ok`.
- Values with a time in the future, from a clock that was wrong, are never here.
- The heating never opens a ticket and does not change `climate`.
- A room can have only heating or lights. Then `had_sensor` is `false`, `status` is `no_data` and `latest` is
  `null`. When the last heating value and the last message about the lights of such a room are older than 7
  days, `GET /api/rooms` no longer returns it, until there is a new one. All other paths still know it. A room
  with `had_sensor` always stays.

`lights` is the latest state of each light in the room, sorted by name, or an empty list. This API cannot change
them, and it has no path for the older states.

- `on` is `null` if the light is not `reachable`. Then nobody knows its state.
- `brightness` is from 1 to 100 %. It is `null` if the light is not on or cannot be dimmed.
- `measured_at` is the time of the last message with this state, and not when the light was switched. `status`
  follows the same rule as for `heating`.
- States with a time in the future, from a clock that was wrong, are never here.
- A light that has been missing for a day while others reported is not in the list any more.
- Lights never open a ticket.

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
out, so the chart must show a gap. `from` and `to` are full steps in UTC. `to` is the end of the
step that is running now, so the newest readings are included.

The API does not judge the battery. The web app calls 15 % or less low.

`PUT /api/rooms/{id}/limits` (admin) with
`{"open_above": 65, "close_below": 60, "minutes": 30}` returns the room. Rules:
`30 <= close_below < open_above <= 95`, both with at most one decimal place, and
`5 <= minutes <= 240`, a whole number. If `close_below` is not lower than `open_above`, both fields
are `invalid`. If two admins change the limits, the last one wins.

## Users (admin)

| Request | Body | Answer |
|---|---|---|
| `GET /api/users` | | `{"items": [User]}` |
| `POST /api/users` | `{"username", "display_name", "role", "password"}` | 201 User. The password is temporary: `must_change_password` is true |
| `PATCH /api/users/{id}` | any of `display_name`, `role`, `active` | 200 User |
| `PUT /api/users/{id}/password` | `{"password"}` | 204. Temporary password. All sessions of the user end, and no browser is known any more |

```json
{"id": 2, "username": "sam", "display_name": "Sam", "role": "resident", "active": true,
 "must_change_password": true, "created_at": "2030-01-01T12:00:00Z", "last_login_at": null}
```

- `username`: 3 to 32 characters from `a-z 0-9 . _ -`, stored in lower case, cannot be changed.
  `display_name`: 1 to 60 characters.
- Users are never deleted, because tickets and the audit log refer to them. They are set to
  inactive. This ends their sessions at once, and so does a new role. An inactive user has no known
  browsers any more.
- There is always at least one active admin (`last_admin`).

`GET /api/people` (both roles) returns `{"items": [{"id", "display_name"}]}` with the active users,
to choose an assignee.

## Tickets (both roles)

| Request | Body | Answer |
|---|---|---|
| `GET /api/tickets?state=open\|closed\|all` | | a page of Tickets. Normally `open` |
| `GET /api/tickets/{id}` | | Ticket with `history` |
| `PATCH /api/tickets/{id}` | `{"version", ...}` and any of `status`, `priority`, `assignee_id` | Ticket with `history` |
| `POST /api/tickets/{id}/comments` | `{"text"}` | 201 Ticket with `history` |
| `POST /api/tickets/{id}/reopen` | `{"version", "reason"}` | 200 Ticket with `history` |

```json
{
  "id": 7,
  "number": "INC-000007",
  "kind": "humidity",
  "room": {"id": 3, "name": "bathroom"},
  "status": "in_progress",
  "priority": "medium",
  "assignee": {"id": 1, "display_name": "Alex"},
  "opened_at": "2030-01-01T12:00:00Z",
  "due_at": "2030-01-02T12:00:00Z",
  "overdue": false,
  "reopened_at": null,
  "closed_at": null,
  "version": 3,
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
  ticket can only get comments or be reopened: `PATCH` is 409 `conflict`.
- **Reopen:** only a closed ticket (otherwise 409 `conflict`), and only if the room has no other
  open ticket (otherwise 409 `room_has_open_ticket`). The `version` must be the current one. The
  `reason` follows the rules of a comment, and stands in the history as `text`. The ticket is then
  `in_progress`, `closed_at` is `null`, and `reopened_at` is the time of the request. It stays the
  time of the last reopening when the ticket is closed again. Without a reopening, it is `null`.
- `assignee` is `null` or `{"id": 1, "display_name": "Alex"}`. `assignee_id: null` removes the
  assignee. A new assignee must be an active user (`invalid`). A user who becomes inactive stays
  the assignee until someone changes it.
- `priority` and target time after the opening, or after the last reopening: `critical` 4 hours,
  `high` 8 hours, `medium` 24 hours, `low` 72 hours. Without the second rule, a reopened ticket would
  be overdue at once. A new ticket has `medium`. A new priority changes `due_at`. `overdue` is true if
  the ticket is not closed and `due_at` is in the past.
- `actor` is `null` for the system. The `kind` of an entry in `history` is `opened`, `changed`,
  `comment`, `closed` or `reopened`. Only `comment` and `reopened` have a `text`. A person who closes a
  ticket and changes other fields in the same request makes one entry, `closed`, with all `changes`.
  If the system closes a ticket, `changes` has the `status`. After a reopening, the first opening and
  all earlier closings stay in the history.
- `closed_at` is never before `opened_at` or `reopened_at`, even if the clock was wrong in between.
- `opened_at`, `closed_at` and the `time` of entries by the system are the times of the readings.
  Entries by people have the time of the request. `history` has the order in which the entries were
  made. After an interruption, the `time` of an entry by the system can therefore be earlier than
  the one before.
- `highest_humidity` is the highest value from the first reading that counted for the opening until
  the closing. While the ticket is open, it is calculated for each answer, also with readings that
  arrive late. So it can go up without a new `version`. The closing stores it, and then it stays the
  same. After a reopening, it is calculated again from the first opening on, so also with the time in
  which the ticket was closed. If a ticket stays open for longer than the readings are kept, a high
  value from the deleted ones is lost, except those that opened it. After somebody has set
  the clock, the highest value until then still counts, and new ones count as soon as their times are later
  than those of the old readings. Readings that are marked as wrong do not count, except those that
  opened the ticket.
- Numbers go up, but some can be missing.
- `version` starts at 1 and goes up by 1 with each request that changes the ticket, also with a
  comment. A change of several fields is one entry in `history`. A request that changes nothing
  adds no entry. `PATCH` must send the current version, comments do not need it. If it
  is not the current one, the answer is 409 `conflict`, so that two people do not overwrite each
  other.
- A comment has 1 to 2000 characters and is plain text. The web app must never show it as HTML.
- A room has at most one open ticket. The database enforces this.

### When tickets open and close

The worker checks every room once a minute. It uses the times of the readings, so the result is
the same after an interruption. It checks each reading only once, and only a **new** reading, later
than all that were checked before, can open or close a ticket.

- **Open:** the average of all readings of the last `minutes` is above `open_above`, there are enough
  of them, and the room has no open ticket. Nothing else counts, so the newest reading itself can be
  lower.
  - The last `minutes` end with the new reading. A reading that is exactly `minutes` older does not
    count any more. With one reading per minute, 30 minutes are 30 readings.
  - The average is that of the readings, each with the same weight. It is calculated without rounding.
    An average that is exactly `open_above` is not above it.
  - Enough readings: less than 10 minutes in a row are without one, also at the beginning of the
    `minutes`, and at least half as many different minutes of the clock have one as `minutes`. So with
    30 minutes, a sensor that was silent needs 21 minutes with readings before a ticket opens.
- **Close:** all readings of the last `minutes` are below `close_below`. This works in every
  status, and also if a person changed the ticket. The system is the actor.
  - This means a series that lasts at least that long, without a gap of 10 minutes or more. One
    reading that is not below `close_below` starts it again. It can begin before the opening.
- A silent sensor never opens or closes a ticket. Rejected readings do not count as readings.
- **Closed by a person:** then there is a pause, in which no ticket opens. It ends in one of two ways:
  - With the first reading after the closing that is below `close_below`. Only this reading and later
    ones count for the average. So the next ticket needs at least 21 more minutes with a time of 30
    minutes, and the humid time before never opens it.
  - Without such a reading, 12 hours after the closing. Then all readings after the closing count.

  The last closing or reopening in the room decides, whatever its time says. If it was a closing by
  the system, there is no pause.
- **Reopened:** only readings after the last reopening close the ticket.
- **Changed limits** apply from the next new reading. Older readings count for the average and for the
  series, but do not open or close a ticket themselves. `details` of a ticket keep the limits from its
  opening, and closing uses the current ones.
- **After an interruption**, all new readings are checked in the order of their times, with the
  current limits. So a room that was too humid only in between gets a ticket that is already closed.
  But if a person closed or reopened a ticket in the meantime, the readings before that do not open or
  close anything any more.
- **Late readings**, from a time that was already checked, do not open or close a ticket. They only
  count for the average and the series of later ones. Readings in the future wait until it is their
  time. If the clock was not set for an hour and they are still more than 5 minutes ahead, they are
  marked as wrong. Then no part of the API ever shows or counts them, also when their time comes. Only
  a reading with exactly the same time and other values replaces them, when that time is there.
- **A wrong clock:** if somebody sets the clock back, the check waits until the time of the last
  checked reading comes again. If that takes longer, it goes on when the clock was not set for an
  hour. Readings from later than the end of that hour are then marked as wrong too.
- **After the clock was set**, forward or back, the check of all rooms begins again. A pause is over, and
  only new readings open or close a ticket. After the clock was set back, those with the same times as
  old ones do not count, for one hour at most. The next ticket can open up to about an hour and a half
  later. A room with readings that are marked as wrong begins again too.
- Readings from before this function was installed do not create tickets. This is also true for rooms
  that become known later.

## Audit log (admin)

`GET /api/audit-log` returns a page of:

```json
{"id": 12, "time": "2030-01-01T12:05:00Z", "actor": {"id": 1, "display_name": "Alex"},
 "action": "user.created", "target": "user:2", "details": {"username": "sam", "role": "resident"}}
```

`actor` is `null` for the system or the command line. Actions: `login.succeeded`,
`login.failed`, `logout`, `password.changed`, `password.reset`, `user.created`, `user.changed`,
`room.limits_changed`, `ticket.opened`, `ticket.changed`, `ticket.commented`, `ticket.closed`,
`ticket.reopened`.
Details never contain passwords, tokens, network addresses, or the text of comments and reasons.

- `user.created` has `username` and `role`.
- `user.changed` has `username` and `changes`, with the old and the new value of each field that
  is different: `{"username": "sam", "changes": {"role": ["resident", "admin"]}}`.
- `logout` is also the entry if a login ends the session that this browser had, so it comes before
  `login.succeeded` or `login.failed`.
- `login.failed` has `actor: null`. If the user exists, `target` is the user and the details have
  `username`. Otherwise `target` is `null` and the details are empty, because people sometimes
  type their password into the wrong field.
- `ticket.opened`, `ticket.changed`, `ticket.commented`, `ticket.closed` and `ticket.reopened`
  have the `target` `ticket:7`, and `number` and `room`, the name of the room. If fields were changed,
  they also have `changes`, as in the history of the ticket:
  `{"number": "INC-000007", "room": "bathroom", "changes": {"status": ["new", "closed"]}}`.
  With a new assignee, `changes` also has the IDs, because two people can have the same name:
  `{"assignee": [null, "Sam"], "assignee_id": [null, 2]}`. `ticket.closed` also has the
  `highest_humidity` that the closing stores.
- `room.limits_changed` has the `target` `room:3` and `changes`, with the limits that are different:
  `{"changes": {"open_above": [65.0, 70.0]}}`. The same limits again make no entry.
- All other details are empty.
- `time` is when the entry was saved, also for changes by the system.

A change, its entry in the history and its entry in the audit log are saved together in one
transaction, or not at all. This is also true for changes by the system.

## Other

`GET /api/health` needs no login and returns `{"status": "ok"}`, or 503 if the database does not
answer. All other paths outside `/api` belong to the web app.

`docs/openapi.json` is made by `uv run python -m home_control_room.server.api.openapi`. A test
fails if it is outdated. The server itself does not deliver it.

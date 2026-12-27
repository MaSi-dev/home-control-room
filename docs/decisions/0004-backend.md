# 0004: Backend

Date: 2026-12-25. Status: proposed by a developer, open for the Product Owner.

The main decisions are in [0002](0002-web-api.md). These came up while building.

| Decision | Why | Not chosen |
|---|---|---|
| Argon2id with 64 MiB and 3 rounds, 2 at a time, 12 may wait (8 before [0007](0007-login-limit.md)) | More than OWASP asks for, and many logins at once cannot fill the memory | Unlimited, or a weaker hash |
| A login attempt is counted before the password is checked, and removed if it was right | Many requests at the same time get no extra tries | Counting afterwards |
| The attempt stores a hash of the user name | People type passwords into the wrong field | Plain text |
| Every login first ends the session of the browser, in a transaction of its own, before the body is read. So it also ends if the login is refused. Requests from other websites are refused before this | Someone else may want to log in. After a wrong password, they must not be in the session of the person before | Ending it only after a successful login |
| The CSRF token is calculated from the session token | Nothing more to store. It does not reveal the session token | A second random value in the database |
| Changes by users wait for each other (a lock in the database). `sessions.change_by` first takes all locks and then checks the session and role again | Two admins cannot remove each other at the same time, and nobody saves a change after losing the right | Checking only at the start of a request |
| `audit.record` works only inside of a transaction | A change and its entry are saved together or not at all | A rule only in the documentation |
| Normal functions with a small connection pool, no `async` for the database | Simple code, and enough for a home | Asynchronous database access |
| The files of the web app are read into memory at the start | A request can only choose one of them, so no path leads to another file | Reading files by the path of the request |
| Docker builds the web app in a stage of its own | The Pi needs no Node.js, and nothing of it is in the finished image | Building it by hand, or committing the result |
| The API of the demo listens on a second Docker network without address translation. The real one has no port since [0010](0010-https.md) | The port works, but the API cannot reach the internet | A normal network |
| Backups contain no sessions, known browsers and login attempts, and a restore deletes them | An old session never works again | Keeping them |
| A backup of the demo is refused | Its passwords were shown on a screen | Trusting the user |
| The demo runs at `127.0.0.1`, the web app of the developers at `localhost` | Browsers do not separate cookies by port. Chrome, Edge and Firefox keep secure cookies on both | `demo.localhost`, which not every program can find |
| The audit log also refuses changes by the owner of the table | A mistake in a later migration cannot change it | Only rights |

## What the programs may do in the database

Each program has its own role and password. Only the migrations, backup, restore and the demo use the
owner of the tables, `hcr_owner`.

| | `hcr_api`: API, `create-admin`, `reset-password` | `hcr_worker`: worker |
|---|---|---|
| Rooms | read, change the limits, note when a person closed or reopened a ticket | read, add without limits of its own, note rejections, what is checked, that the system closed a ticket, and corrections of the clock |
| Readings | read | read, add, delete, mark as wrong |
| Users | read, add, change; not rename or delete | nothing |
| Sessions, known browsers, failed logins | everything that a login needs | nothing |
| Tickets | read, change | read, add, change, also the start after a correction of the clock; not the priority or the assignee |
| History of the tickets | read, add | only add, as the system |
| Audit log | read, add | only add, as the system |

"Add" is a right for single columns. All others get their value from the database, for example the time
of a login or the status of a new ticket. A program that needs one more column needs a migration.

Until version 4 of the database, both used the role `hcr_app`. It stays without a login and without
rights, because the first migrations give it rights. PostgreSQL would refuse them without the role.

## Known limits

- **Safari** does not keep cookies with the prefix `__Host-` on `http://localhost`. Tested on
  macOS 27.0.1 with its WebKit: a plain `Secure` cookie is kept, one with the prefix is not. The
  prefix stays, because it protects the session. **Solved** for the real server by
  [0010](0010-https.md). For the demo, use Chrome, Edge or Firefox.
- Behind the port of Docker, all clients have the same network address. So 20 failed logins of
  anyone lock the login of everyone for up to 15 minutes. **Solved** by [0007](0007-login-limit.md) for
  browsers that have logged in before, and for the real server also by [0010](0010-https.md): the API
  gets the address of each device from the proxy.
- The worker can delete all readings, open and close tickets, and add wrong entries to the audit log and
  to the history of the tickets, but not in the name of a person. The API can change all users and
  sessions, and also add wrong entries. This is their work, so rights cannot prevent it.
- If the update to two roles is interrupted, the programs of the old version may have no rights until it
  is repeated. Readings wait in the broker.
- Someone who controls the database itself can remove the protection of the audit log.

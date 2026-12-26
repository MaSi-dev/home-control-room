# 0004: Backend

Date: 2026-12-25. Status: proposed by a developer, open for the Product Owner.

The main decisions are in [0002](0002-web-api.md). These came up while building.

| Decision | Why | Not chosen |
|---|---|---|
| Argon2id with 64 MiB and 3 rounds, 2 at a time, 12 may wait (8 before [0007](0007-login-limit.md)) | More than OWASP asks for, and many logins at once cannot fill the memory | Unlimited, or a weaker hash |
| A login attempt is counted before the password is checked, and removed if it was right | Many requests at the same time get no extra tries | Counting afterwards |
| The attempt stores a hash of the user name | People type passwords into the wrong field | Plain text |
| The CSRF token is calculated from the session token | Nothing more to store. It does not reveal the session token | A second random value in the database |
| Changes by users wait for each other (a lock in the database) and check the session and role again (`sessions.change_by`) | Two admins cannot remove each other at the same time, and nobody saves a change after losing the right | Checking only at the start of a request |
| `audit.record` works only inside of a transaction | A change and its entry are saved together or not at all | A rule only in the documentation |
| Normal functions with a small connection pool, no `async` for the database | Simple code, and enough for a home | Asynchronous database access |
| The files of the web app are read into memory at the start | A request can only choose one of them, so no path leads to another file | Reading files by the path of the request |
| Docker builds the web app in a stage of its own | The Pi needs no Node.js, and nothing of it is in the finished image | Building it by hand, or committing the result |
| The API listens on a second Docker network without address translation | The port works, but the API cannot reach the internet | A normal network |
| Backups contain no sessions, known browsers and login attempts, and a restore deletes them | An old session never works again | Keeping them |
| A backup of the demo is refused | Its passwords were shown on a screen | Trusting the user |
| The demo runs at `127.0.0.1`, the real server at `localhost` | Browsers do not separate cookies by port. Chrome, Edge and Firefox keep secure cookies on both | `demo.localhost`, which not every program can find |
| The audit log also refuses changes by the owner of the table | A mistake in a later migration cannot change it | Only rights |

## Known limits

- **Safari** does not keep cookies with the prefix `__Host-` on `http://localhost`. Tested on
  macOS 27.0.1 with its WebKit: a plain `Secure` cookie is kept, one with the prefix is not. The
  prefix stays, because it protects the session, and the problem ends with HTTPS. Until then,
  use Chrome, Edge or Firefox.
- **Solved by [0007](0007-login-limit.md) for browsers that have logged in before:** behind the port
  of Docker, all clients have the same network address. So 20 failed logins of anyone locked the login
  of everyone for up to 15 minutes. This is still true for new browsers. A later proxy for HTTPS must
  pass on the real address, and only this proxy may be trusted.
- All programs share the database role `hcr_app`. So the worker could also read the users.
- Someone who controls the database itself can remove the protection of the audit log.

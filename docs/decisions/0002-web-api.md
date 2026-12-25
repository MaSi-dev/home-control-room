# 0002: Web API, login and web app

Date: 2026-12-25. Status: proposed by the lead developer, open for the Product Owner.

| Decision | Why | Not chosen |
|---|---|---|
| The contract in [api.md](../api.md) comes first | Backend and web app can be built at the same time | Agree while building |
| FastAPI also delivers the web app | One address, so no CORS and `SameSite=Strict` cookies work | A separate web server |
| Sessions in the database, cookie with a random token | Can be ended at once, for example if a phone is lost | JSON Web Tokens |
| Argon2id for passwords (`argon2-cffi`) | Current recommendation of OWASP | bcrypt, PBKDF2 |
| CSRF token plus check of `Origin` and `SameSite=Strict` | Three simple, independent barriers | A CSRF library |
| Failed logins are counted in the database | Still counted after a restart, no Redis | Counting in memory |
| SQL with psycopg, no ORM | Few tables, few dependencies, less memory on the Pi | SQLAlchemy, Alembic |
| The audit log is append-only by database rights and a trigger | A bug in the program cannot change it either | A rule only in the program |
| Users are set to inactive, never deleted | Tickets and the audit log refer to them | Delete |
| Humidity limits are in the database, admins change them in the app | Possible on the phone, and each change is in the audit log | A config file |
| Preact, Vite and our own SVG charts | A few kB instead of a big framework and chart library | React, Chart.js |

## Open: HTTPS in the home network

Secure cookies and installing the web app on a phone need HTTPS. Until the Product Owner has
decided how, the web port is only open on the Pi itself (`127.0.0.1`), and other computers use
an SSH tunnel.

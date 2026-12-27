# 0001: Storage of the readings

Date: 2026-12-25. Status: proposed by the lead developer, open for the Product Owner.

| Decision | Why | Not chosen |
|---|---|---|
| MQTT broker (Mosquitto) between collectors and database | Keeps readings while the server is updated or the database is down. More collectors can follow | Collectors write to the database |
| The collector uses a Unix socket, a file, to reach the broker | Its service keeps running without any network access | Open a port on the Pi |
| PostgreSQL 18 | Also fits tickets, users and the audit log of later steps | SQLite, a special time series database |
| A reading is confirmed only after the commit | An outage of the database loses nothing | Keep readings in the memory of the worker |
| Until the clock was not set for an hour, the worker also stores readings that seem to be too old or from the future. Later it skips them. Only a time before 2020 or after 2099 is always wrong | After a start without network, the clock of a Pi can be behind by days. Then the readings that waited in the broker seem to be from the future, but they are right | Leaving them in the broker, which would hold back the new ones |
| A rejection from the future is never stored, and an older one never replaces a newer one | It would hide the current warning. The collector sends a warning again while the problem exists | Correcting it later |
| The worker looks at both clocks once in each round and uses this moment for all decisions. Directly before it skips, deletes or marks something, it looks again | The clock can be set between two decisions. If it was, nothing is lost | Asking for the time wherever it is needed |
| Room and time are the primary key | A message that arrives twice is stored once | Look for duplicates in the program |
| Numbered SQL files and a small runner of our own | About 100 lines, no ORM, no big dependency | SQLAlchemy, Alembic |
| One database role for the owner of the tables, and one for each program, with rights by name ([0004](0004-backend.md#what-the-programs-may-do-in-the-database)) | A bug in a program cannot change the tables, or reach the data of the other program. The audit log can become append-only | One role for everything |
| Docker Compose with pinned images, no published port (later one for the web app, see [0004](0004-backend.md)) | The same on the Pi, in CI and on a laptop | Install everything in the system |
| Passwords are random files in `secrets/` | Not visible in settings, command lines or logs | Environment variables |

Details that are easy to break:

- The normal loops of `paho-mqtt` open a network socket, which the sandbox of the collector
  forbids. So asyncio watches the connection in `collectors/publisher.py`.
- The broker uses the user name as client ID. Otherwise the collector could take over the
  waiting messages of the worker.
- The worker subscribes before it opens the database. A new broker drops messages until then.
- A restore fills and migrates a second database. Two renames in one transaction replace the
  real one. The old one is deleted only after all programs run, see
  [0009](0009-backup-and-update.md).
- Everything that reads readings must ignore those with `clock_was_wrong`, and those from more than 5
  minutes in the future. The second become the first when the clock was not set for an hour, see
  [0006](0006-humidity-tickets.md).
- Old readings are deleted only after the clock was not set for an hour. A clock that is already
  wrong when the worker starts, and stays wrong for an hour, is not noticed.

## Known limits

- If the broker is killed or the Pi loses power **while the database is down**, up to one minute
  of waiting readings is lost. The broker saves them every 60 seconds.
- The broker keeps 50 000 messages, about 3 days for 10 sensors, and at most 16 MB of them. After that
  it drops new ones.
- Without the broker, the collector keeps 6000 readings in memory, 10 hours for 10 sensors, and
  drops the oldest. A restart of the collector loses them. They are still in its log.
- Docker networks keep other computers out, but programs on the Pi itself can reach the
  containers by their address. They still need a password.

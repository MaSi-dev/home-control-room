# Status

As of 2026-12-25. All six parts of the night are built, tested and merged into `develop`. **Nothing
is in `main`.** Nothing was tested on a real Pi or with real sensors yet, and the Product Owner has
not accepted anything yet.

## Finished

| Part | Pull request | Review findings, all fixed |
|---|---|---|
| 0 Collector as a service | [#2](https://github.com/MaSi-dev/home-control-room/pull/2) | 2 high, 5 medium, 1 low |
| API contract, search for private data | [#3](https://github.com/MaSi-dev/home-control-room/pull/3) | 3 high, 5 medium, 1 low |
| 1 Storage | [#4](https://github.com/MaSi-dev/home-control-room/pull/4) | 4 high, 4 medium |
| 2 Backend | [#6](https://github.com/MaSi-dev/home-control-room/pull/6) | 2 high, 5 medium, 3 low |
| 3 Web app | [#5](https://github.com/MaSi-dev/home-control-room/pull/5) | 2 high, 7 medium, 2 low |
| 4 Imitated sensors | [#7](https://github.com/MaSi-dev/home-control-room/pull/7) | 3 high, 2 medium, 1 low |
| 5 Humidity tickets | [#8](https://github.com/MaSi-dev/home-control-room/pull/8) | 2 high, 8 medium, 2 low |

All checks were green before each merge, and the search for private data found nothing. Each part had
one review by GPT-6.3 Astra. The fixes were checked with tests, but **not reviewed again**.

One point of the review of part 1 was not followed: the collector keeps its readings in its own log
for up to 8 days. The Product Owner had accepted this for the service before.

## Try the demo

You need Docker. This starts everything with invented data and prints the address and the logins:

```sh
git switch develop && git pull && deploy/server.sh demo
```

Open http://127.0.0.1:8081 in Chrome, Edge or Firefox, **not in Safari**. `deploy/server.sh demo-stop`
removes it again. What to look at: the open ticket of the bathroom, the suspicious bedroom, the
charts, and as admin the users, the limits of a room and the log.

## Test on the Pi

Do this in order. The [README](../README.md) explains each step.

1. `git fetch && git switch develop && git pull`
2. **Enter the address of each sensor in the config file.** The update stops until this is done. If
   the service is already installed, follow
   [these steps](../README.md#update-from-a-version-without-addresses), otherwise
   [these](../README.md#read-real-sensors). Never show the addresses to anyone, also not to an AI.
3. Service: `deploy/govee-service.sh install`. Then check that readings return after
   - `sudo systemctl restart bluetooth`, within about 2 minutes
   - a restart of the Pi
   - taking the batteries out of a sensor, waiting for the warning after 10 minutes, and putting them
     back in
4. Server: `sudo apt install docker.io docker-compose`, `deploy/server.sh install`,
   `deploy/server.sh create-admin`. Open the web app through the
   [SSH tunnel](../README.md#web-app-on-the-server).
5. Let it run for some days. **Look for rooms that are wrongly suspicious**, for example after a
   shower or with an open window. The limits come from a model, not from real sensors.
6. After a long shower, look whether a ticket opens and closes again.
7. `deploy/server.sh backup`, then `restore` with this file. Copy a backup to another computer.
8. `deploy/server.sh status`, and `free -m` to see how much memory is left.

## Decisions for the Product Owner

1. **HTTPS at home.** Phones, Safari and installing the web app need it. Until then, it only works
   through an SSH tunnel. Suggestion: the web server Caddy on the Pi with its own certificate. It
   costs nothing and needs no account, but the certificate must be installed once on each phone.
   Alternative: Tailscale, which is easier but needs an account.
2. **Accept parts 0 to 5**, after the test on the Pi, and then merge `develop` into `main`.
3. **Accept the decisions** [0001 to 0006](decisions), with these dependencies: FastAPI, uvicorn,
   psycopg, argon2-cffi and paho-mqtt for the server, and Preact, Vite and Playwright for the web app.
4. **Tickets:** are the target times right (4, 8, 24 and 72 hours, and medium for each new ticket)?
   Is a new ticket 30 minutes after a manual closing too soon? Should old tickets be deleted some
   day? Should it be possible to open a closed ticket again?
5. **Turn on the search for private data before each push:** `git config core.hooksPath .githooks`

## Open points

No high or medium finding is open. Known limits:

- Not tested: a real Pi, real phones, a real screen reader, Firefox.
- A room whose humidity moves around the limit may get no ticket, because all readings of 30 minutes
  must be above it.
- Moving a sensor to a very different place, such as the balcony, can pause its room for about 10
  minutes. False values close to the real ones are not noticed.
- If the Pi loses power while the database is down, up to one minute of readings is lost.
- 20 wrong passwords block new logins for everyone for up to 15 minutes.
- The roadmap still asks to check [repeated readings](roadmap.md#repeated-readings) with the real
  sensors.

Not started, as ordered: Bosch, IKEA, camera, trip mode, phone alerts and AI.

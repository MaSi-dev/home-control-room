# Status

As of 2026-12-27. The parts A to G of the day are built and tested, with **simulated data only**. They are in
the pull requests below. Nothing was tested on a real Pi, with real sensors or with real devices yet, and the
Product Owner has not accepted anything yet.

## Parts of the day

| Part | Pull request | What it brings |
|---|---|---|
| A Review of all of `develop` | [#12](https://github.com/MaSi-dev/home-control-room/pull/12), [#13](https://github.com/MaSi-dev/home-control-room/pull/13), [#11](https://github.com/MaSi-dev/home-control-room/pull/11) | Separate database roles, safe backup, restore, update and way back, and a limit for logins that locks out nobody else |
| B HTTPS at home | [#16](https://github.com/MaSi-dev/home-control-room/pull/16) | Caddy with its own certificate authority, only for the home network |
| C Ticket rules | [#14](https://github.com/MaSi-dev/home-control-room/pull/14) | Average over 30 minutes, a pause after a closing, reopening with a reason |
| D Mould risk | [#15](https://github.com/MaSi-dev/home-control-room/pull/15) | An estimate for each room, with advice about airing |
| E Bosch heating | [#17](https://github.com/MaSi-dev/home-control-room/pull/17) | Temperature, target temperature and valve, read-only |
| F IKEA lights | [#18](https://github.com/MaSi-dev/home-control-room/pull/18) | On or off, brightness and reachable, read-only |
| G AI adviser | [#10](https://github.com/MaSi-dev/home-control-room/pull/10) | A proposed decision, no code |
| All together | [#19](https://github.com/MaSi-dev/home-control-room/pull/19) | Joins the parts, README, roadmap and this page |

They build on each other in this order: #12, #13, #14, #15, #17, #18, with #16 on #13. #19 contains all of
them except #10 and #11. **None of them is merged into `develop` yet**, because the others build on #12 and #13.

## Reviews

A second AI model reviewed the parts and checked the fixes at most twice, as ordered.

| Pull request | State |
|---|---|
| #15 | Accepted |
| #18 | Accepted. Later it got small changes to fit the last fixes of #17, which were not checked |
| #10, #11, #12, #13, #14, #17 | Drafts. All findings are fixed, but the last fixes were not checked again |
| #13, #16 | The security part has no complete independent review, see [below](#not-tested) |

The [parts of the night before](https://github.com/MaSi-dev/home-control-room/pulls?q=is%3Apr+is%3Amerged) are
merged into `develop`. **Nothing of them is in `main`.**

## Try the demo

You need Docker. This starts everything with invented data and prints the address and the logins:

```sh
deploy/server.sh demo
```

Open http://127.0.0.1:8081 in Chrome, Edge or Firefox, **not in Safari**. `deploy/server.sh demo-stop`
removes it again. What to look at: the ticket of the bathroom, the suspicious bedroom, the risk of mould, the
heating and the lights, and as admin the users, the limits of a room and the log.

## Test on the Pi

Only after the pull requests are merged into `develop`. Do this in order. The [README](../README.md) explains
each step.

1. If a server is already installed: `deploy/server.sh backup`, and copy the file to another computer.
2. `git fetch && git switch develop && git pull`
3. **Enter the address of each sensor in the config file.** The update stops until this is done:
   [an installed service](../README.md#update-from-a-version-without-addresses),
   [a new one](../README.md#read-real-sensors). Never show the addresses to anyone, also not to an AI.
4. `deploy/govee-service.sh install`. Then check that readings return after
   - `sudo systemctl restart bluetooth`, within about 2 minutes
   - a restart of the Pi
   - taking the batteries out of a sensor, waiting for the warning after 10 minutes, and putting them back in
5. `sudo apt install docker.io docker-compose`, `deploy/server.sh install` and `deploy/server.sh create-admin`
6. The [firewall](../README.md#firewall), in exactly this order, or SSH is blocked.
7. `deploy/server.sh certificate`, and install it on each device: [English](guides/phone.en.md),
   [Deutsch](guides/phone.de.md). Then `deploy/server.sh backup-authority`.
8. `deploy/server.sh backup`, then `restore` with this file. Copy a backup to another computer.
9. `deploy/server.sh status`, and `free -m` to see how much memory is left.
10. Let it run for some days. **Look for rooms that are wrongly suspicious**, for example after a shower or
    with an open window, and for tickets that open too often.
11. Only then, one after the other: [Bosch](../README.md#heating-with-a-bosch-controller) and
    [IKEA](../README.md#lights-from-an-ikea-gateway). Read the terms of Bosch before.

## Not tested

- A real Pi, its SD card and Raspberry Pi OS. The tests use Debian 13, also with an ARM processor.
- A real power failure. The tests kill the programs at many different moments.
- Real iPhones and Android phones, and Safari on a Mac with the certificate installed. The tests use the
  browser engines WebKit, Firefox and Chromium at the size of a phone.
- A real Bosch controller. Its certificate may not pass our strict check. Then nothing is sent, and we must
  decide again.
- A real IKEA gateway.
- A real screen reader.
- **The security of #13 and #16 has no independent review.** A safety filter of the reviewer's provider
  stopped it. Our own tests cover the firewall, forged headers, rights of the keys and damaged backups.

## Known limits

Each [decision record](decisions) lists its own. The most important ones:

- An ordinary shower of 10 minutes opens a ticket. The limits of each room can be changed.
- After the clock of the Pi was wrong, for example after a power failure without network, the check of each
  room begins again. A ticket can then come too early, or up to an hour and a half late. A battery for the
  clock of the Pi 5 makes this rare.
- The risk of mould is an estimate. In summer and in well insulated buildings it is too high.
- After an update that failed and had changed tables, the server stays stopped until somebody decides.
- The keys for Bosch and IKEA could also change devices if somebody steals them, because both have no key that
  can only read.
- The states of lights show habits, such as when nobody is at home.
- The roadmap still asks to check [two things](roadmap.md#to-check-with-the-real-sensors) with real sensors.

## Decisions for the Product Owner

1. Accept each part, after the test on the Pi, and then merge `develop` into `main`.
2. Accept the [decisions](decisions). New are 0007 to 0014.
3. Is the design of the AI adviser ([#10](https://github.com/MaSi-dev/home-control-room/pull/10)) right?
   Nothing of it is built before.
4. Should an ordinary shower open a ticket? If not, a longer time for the bathroom helps.

Not started, as ordered: camera, trip mode, phone alerts, switching any device, AI code, and access from
outside the home.

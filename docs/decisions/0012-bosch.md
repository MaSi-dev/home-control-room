# 0012: Heating values from a Bosch controller

Date: 2026-12-26. Status: ordered by the Product Owner. The details are proposed by the lead developer
and a developer.

Ordered: a collector for the local Bosch Smart Home Controller (room temperature, target temperature and
valve position), read-only, with a simulator, a pairing that the Product Owner runs, keys that stay on the
Pi, and a checked certificate.

How to use it is in the [README](../../README.md#heating-with-a-bosch-controller).

**Before the pairing, the Product Owner must read the
[terms of Bosch](https://github.com/BoschSmartHome/bosch-shc-api-docs#terms-and-conditions).** As we
understand them, and we are no lawyers: only private people may use this interface, and not for money. The
terms also have a clause about apps, by which their developers give Bosch rights to distribute them. This
matters because our code is public.

## Read-only

Bosch has no role that can only read. We use the one with the fewest rights, `ROLE_RESTRICTED_CLIENT`, and
it can still change devices. So only our own code prevents it:

- One function sends requests. It refuses everything that is not in a fixed list.
- The list has `GET` for rooms, devices and their values. `POST` is only there for long polling, which asks
  for news, and in a module of its own for the pairing.
- The tests search the code for other methods. The simulator records every request of a complete run, and
  any other request fails the test.
- The web app shows text only, without anything that looks like a control.

**Whoever steals the key can control the heating** and other devices of the controller from the home
network. Then remove the client in the Bosch app at once, under Management > Mobile devices. Its name
starts with `oss_home_control_room_`.

## Decisions

| Decision | Why | Not chosen |
|---|---|---|
| A small client of our own, with the standard library | The known library `boschshcpy` contains much code that changes devices, and does not check by default which controller answers | `boschshcpy` |
| Only the root certificate of Bosch is trusted, and it is in our code with its SHA-256 | Another authority, also one that the Pi trusts, cannot make a certificate for a wrong controller | The authorities of the system |
| The name in the certificate must be the ID that was saved in the pairing | The certificate does not contain the address, so the usual check of the name is not possible. Without this one, every controller from Bosch would be accepted | Only checking the root. Saving the fingerprint, because it changes about every two years |
| Everything is checked before the password is sent, and a person compares the ID with the label | Otherwise somebody in between could get the password | |
| A failed check ends the connection. There is no option to skip it | Ordered | |
| The password is typed in, used once and never saved | Afterwards the key is enough | A file or an option |
| `/etc/home-control-room/bosch/` belongs only to the user of this container: folder 0700, files 0400 | Outside of the repository and of `.env`. The other containers cannot see it. Only the pairing may write there | `secrets/`, which belongs to the normal user |
| Long polling, and a complete read at the start, after errors and once an hour | Bosch asks for few requests | Asking every minute |
| A question of long polling is never sent twice. After an error, everything is read before a value counts | The controller gives each news only once. They could be lost together with the connection, and old values would look new | Asking again |
| A room counts only while one of its thermostats can be reached. They are known by their model or their valve | The controller keeps the last temperature of a room, also without any thermostat. Bosch does not promise that each thermostat reports a temperature of its own | Looking for devices with a temperature. Smoke detectors can have one too |
| If a room gets or loses a thermostat, or one can or cannot be reached any more, or the room is deleted, it is unknown until everything was read again, about a second later. After a move, this is true for both rooms | The controller keeps a temperature that nobody measures any more, and does not always send a new one. So nobody knows whether the last value is from now | Only noting the change of this device |
| A target outside of 5 to 30 °C is not known, and the other values of the room stay | These are the limits in the documentation of Bosch | Rejecting everything |
| A new pairing begins without any room. Old names are only suggested if they fit to the name in the controller | After a reset, the controller can give the numbers of the rooms again. Then values would go to a wrong room | Keeping the choice by number |
| Version 3.2 of the interface, see [below](#the-version-of-the-interface) | | 3.12 |
| One message a minute for each room, as from the sensors | The worker, the database and "old after 10 minutes" work in the same way | A message for each change |
| Nothing is sent if the controller has not answered since the last message | Old values must look old | Repeating them |
| The highest valve of a room counts | It shows how much heat the room asks for | An average |
| A table of its own, `heating_readings` | The thermostat is close to the radiator, so its temperature is another one than that of the sensor. It never changes the humidity, tickets or the risk of mould | The table of the sensors |
| A container of its own, which exists only after the pairing | Without Bosch, nothing changes. An error here does not affect the sensors | A part of the worker |
| `data/bosch-paired` switches it on | It stays when an update fails or `.env` is replaced | A line in `.env` |
| "All rooms are fine" is not said while a room has only heating, or while a heating reports nothing | Nobody measures the humidity there, see [0011](0011-mould-risk.md), or nobody knows the state of the heating | Leaving out this room |
| A room that never had a sensor is no longer in the overview when its last heating value is older than 7 days | It has another name now, or was left out in the pairing. Until then it is shown as silent, so that somebody notices a broken controller. If the heating comes back, so does the room. The database notes for each room whether it ever had a sensor, because the readings themselves are deleted some day | Deleting the room. Asking a person |

## The version of the interface

Each request must say a version. We send `3.2`, and the examples of Bosch for Postman send `3.12`.

- The documentation of Bosch has used `3.2` for this since December 2022. Later versions only add things, and
  nothing that we use. Bosch also said that a controller from July 2023 on refuses versions below `3.0`.
- Bosch does not say what a controller does with a version that is newer than its software. It could refuse
  every request. `3.2` avoids this for older controllers.
- The two best known open programs for these controllers, `boschshcpy` and openHAB, also send `3.2`.

If Bosch stops version 3, the collector logs an error of the controller, and the heating becomes silent. A
controller tells the versions that it knows in its public information, so the change is then small.

## A wrong clock

The same rules as for the readings of humidity count, see [0006](0006-humidity-tickets.md): values with a
wrong time are marked as soon as the clock can be trusted, in the same step as the readings. A real value
replaces a marked one, but the same message again does not. What was stored since that moment is never
marked, also if the marking works only later.

One thing is stricter. The clock of a sensor's collector may be 5 minutes ahead. The collector for Bosch
runs on the same computer as the server and has the same clock. So every value from the future is wrong,
and the web app never shows one. As long as the clock can be trusted, the worker does not even store one. It
could be a late message from before a correction of the clock.

## Updates

**A broken connection to Bosch never stops an update, a restore or the return to the version before.** Only
the database, the broker, the web app and the worker decide about these, see
[0009](0009-backup-and-update.md).

1. Until the new version is final, nobody touches the collector. The old one goes on sending, and its
   messages wait in the broker. So a new worker must also understand the messages of the version before.
2. After the web app is open again, the script replaces the collector by the one of the new version.
3. If it does not run after a minute, the script says so, and the update is still complete. Docker goes on
   trying to start it.

The pairing is not part of a version or a backup. All versions use the same files.

## Network

The container is in two networks: the internal one for the broker, and one of its own, with a way out and
without an open port. **Docker does not limit it to the address of the controller.** So a fault in this
program could reach other devices at home and the internet. It would only have the login of the broker for
its own topic, and the files of the pairing. A firewall rule for one address would be a next step. It
belongs together with the firewall of the Pi.

In the broker, the login `bosch` may only write to `hcr/heating/bosch`.

## Privacy

The address, the IDs, the serial numbers and the names from the Bosch app are never in a log, a message or
the database. Only our own names for the rooms are there. The room names from the Bosch app are only shown
during the pairing.

## Memory

Measured on 2026-12-26 on a virtual Debian 13 arm64 machine, with 3 invented rooms:

| | Memory |
|---|---|
| Highest use of the container | 26 MB |
| More for two answers of the largest accepted size, 4 MB each | 36 MB |
| Limit | 96 MB |

## Known limits

- **No real controller was used yet.** The simulator follows the public documentation. The pairing by the
  Product Owner is the first real test.
- Python checks certificates very strictly (`VERIFY_X509_STRICT`). The two public certificates of Bosch
  pass, but nobody knows it of the one in a real controller. If it fails, the message says so, and nothing
  is sent. Then we must decide again, and not simply turn it off.
- The address of the controller must stay the same. Set this in the router, or run the pairing again and
  keep the old key.
- The key is valid for 10 years. The root certificate ends in 2035.
- The values are kept as long as readings. They show when a home is empty, for example if the heating is
  low for days. So keep backups safe.
- All rooms from before this version count as rooms with a sensor, because only sensors could create one. So
  they always stay in the overview.
- After a room with only heating got another name, the old name is shown as silent for 7 days. If the
  heating is switched off for longer, for example in summer at the controller, the room is not in the
  overview. Its values stay in the database until they are too old, but the web app has no way to them.
- A thermostat of a model that we do not know and that has no valve does not count. If the room has no other
  one, the log says that it has no current temperature.
- The simulator is part of the same program, but a normal start never uses it.
- If the clock is corrected by less than about an hour, some wrong values can be shown before they are
  marked. This is the same as for the sensors.
- A version from before this decision does not know the collector. Going back to one stops it, and its key
  stays. The next update starts it again. To delete the key, run `unpair-bosch` before going back.

# Roadmap

Each step is delivered in small pull requests and accepted by the Product Owner
before it counts as finished. The rules are in [AGENTS.md](../AGENTS.md), and what is tested and open is
in [status.md](status.md).

| Step | Goal | Status |
|---|---|---|
| 1 | Sensor collector: read Govee H5075 sensors, or simulate them | Built |
| 2 | Storage: MQTT broker, database, backup | Built |
| 3 | Mobile web app with login, HTTPS at home | Built |
| 4 | Humidity incidents, risk of mould | Built |
| 5 | Bosch and IKEA devices, read-only | Built, never tried with real devices |
| 6 | Camera and trip mode | Planned |
| 7 | AI adviser with human approval, action service | [Design](decisions/0014-ai-adviser.md), nothing built |

"Built" means: tested with simulated data. The tests on the real Pi and the acceptance by the Product
Owner are still open for all steps.

## Step 1: sensor collector

In scope: Bluetooth LE advertisements from Govee H5075 sensors, room names from a config file, one JSON
line per sensor every 60 seconds, warnings for silent and [imitated](decisions/0005-imitated-sensors.md)
sensors, and a simulation. It runs as a [system service](../README.md#run-as-a-service) that starts with
the Pi, recovers from Bluetooth errors and has only the permissions that it needs.

## Step 2: storage

In scope: a broker, a database and a worker in containers, deletion of old readings, a demo on any computer
with Docker, and a [backup, restore and update](decisions/0009-backup-and-update.md) that can fail without a
loss of data. See [decision 0001](decisions/0001-storage.md).

## Step 3: web app

In scope: users with two roles, sessions, an audit log, the web API of [api.md](api.md), a web app with rooms
and charts, and [HTTPS in the home network](decisions/0010-https.md). See
[decision 0004](decisions/0004-backend.md).

Out of scope: access from outside the home.

## Step 4: humidity incidents

In scope: the server opens and closes one ticket per room, with limits for each room, and people handle the
tickets in the web app. The rules are in [decision 0006](decisions/0006-humidity-tickets.md) and
[0008](decisions/0008-ticket-rules.md). The [risk of mould](decisions/0011-mould-risk.md) is only shown and
opens no tickets.

Out of scope: messages to a phone, tickets that people create, AI, and any action on devices.

Later idea: a separate setting for each room, for example for a room with a shower, so that a normal shower
opens no ticket there. Until then, the same rule applies to all rooms. An admin can already change the limits
and the time until a ticket opens for one room.

## Step 5: Bosch and IKEA

In scope: read the [heating](decisions/0012-bosch.md) from a Bosch controller and the
[lights](decisions/0013-ikea.md) from an IKEA gateway, with a simulator for each, and a pairing that only the
Product Owner runs.

Out of scope: changing any device.

## Step 6: camera and trip mode

Not designed yet.

## Step 7: AI adviser and actions

The adviser only suggests. A person approves, and only the action service controls devices, within fixed
limits. The [design](decisions/0014-ai-adviser.md) is written. Nothing is built before the Product Owner has
decided its open points.

## To check with the real sensors

- **Normal changes must not be rejected** as an imitation, for example after a shower or with an open window.
- **Repeated readings:** if Linux passes on an old reading together with other new manufacturer data of the
  same sensor, the reading looks new and could hide a silent sensor. According to its source code, BlueZ 5.82
  clears the old data first with our settings, so this should not happen. The Product Owner accepted this
  limit for step 1.

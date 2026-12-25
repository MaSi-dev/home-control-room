# Roadmap

Each step is delivered in small pull requests and accepted by the Product Owner
before the next one starts. The rules are in [AGENTS.md](../AGENTS.md).

| Step | Goal | Status |
|---|---|---|
| 1 | Sensor collector: read Govee H5075 sensors, or simulate them | In progress |
| 2 | Storage: MQTT broker, database, backup | In progress |
| 3 | Mobile web app with login | In progress |
| 4 | Humidity incidents | In progress. The [points below](#before-step-4) are still open |
| 5 | Bosch and IKEA devices | Planned |
| 6 | Camera and trip mode | Planned |
| 7 | AI adviser with human approval | Planned |

## Step 1: sensor collector

In scope: Bluetooth LE advertisements from Govee H5075 sensors, room names from a
config file, one JSON line per sensor every 60 seconds, warnings for silent sensors,
and a simulation.

Out of scope: database, MQTT, web app and AI.

### Service on the Pi

The collector runs as a system service. It starts with the Pi, recovers from Bluetooth
errors and has only the permissions that it needs. See the
[README](../README.md#run-as-a-service).

## Step 2: storage

In scope: a broker, a database and a worker in containers on the Pi, deletion of old readings,
backup and restore, and a demo with invented sensors on any computer with Docker. See the
[README](../README.md#server) and [decision 0001](decisions/0001-storage.md).

Out of scope: web app, tickets and users.

## Step 3: web app with login

In scope: users with two roles, sessions, an audit log, the web API of [api.md](api.md), and a
web app that shows rooms and charts. See the [README](../README.md#web-app-on-the-server) and
[decision 0004](decisions/0004-backend.md).

Out of scope: tickets and humidity limits, which belong to step 4. Access
from a phone needs HTTPS, which is an
[open decision](decisions/0002-web-api.md#open-https-in-the-home-network).

## Step 4: humidity incidents

In scope: the server opens and closes one ticket per room, with limits for each room, and people
handle the tickets in the web app. See the [README](../README.md#humidity-tickets) and
[decision 0006](decisions/0006-humidity-tickets.md).

Out of scope: messages to a phone, tickets that people create, AI, and any action on devices.

## Before step 4

### Imitated sensors

Built: each sensor is bound to its address, and readings that jump too far are rejected. The web
app shows such a room as suspicious. See [decision 0005](decisions/0005-imitated-sensors.md), also
for what this cannot prevent.

Still open: check with the real sensors that normal changes are not rejected, and the acceptance
by the Product Owner.

### Repeated readings

If Linux passes on an old reading together with other new manufacturer data of the same
sensor, the reading looks new and could hide a silent sensor. According to its source code,
BlueZ 5.82 clears the old data first with our settings, so this should not happen. The
Product Owner accepted this limit for step 1.

Goal: check with the real sensors and the BlueZ version on the Pi whether this happens, and
whether humidity incidents need protection against it.

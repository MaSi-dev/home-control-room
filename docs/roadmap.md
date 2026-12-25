# Roadmap

Each step is delivered in small pull requests and accepted by the Product Owner
before the next one starts. The rules are in [AGENTS.md](../AGENTS.md).

| Step | Goal | Status |
|---|---|---|
| 1 | Sensor collector: read Govee H5075 sensors, or simulate them | In progress |
| 2 | Storage | Planned |
| 3 | Mobile web app with login | Planned |
| 4 | Humidity incidents | Planned |
| 5 | Bosch and IKEA devices | Planned |
| 6 | Camera and trip mode | Planned |
| 7 | AI adviser with human approval | Planned |

## Step 1: sensor collector

In scope: Bluetooth LE advertisements from Govee H5075 sensors, room names from a
config file, one JSON line per sensor every 60 seconds, warnings for silent sensors,
and a simulation.

Out of scope: database, MQTT, web app and AI.

### Next small task: recover from a Bluetooth restart

Today the collector may stop receiving data if the Bluetooth service on the Pi restarts.
It then only warns about silent sensors until someone restarts it.

Goal: the collector must recover by itself, or exit with an error so that a system
service can restart it.

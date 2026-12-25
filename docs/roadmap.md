# Roadmap

Each step is delivered in small pull requests and accepted by the Product Owner
before the next one starts. The rules are in [AGENTS.md](../AGENTS.md).

| Step | Goal | Status |
|---|---|---|
| 1 | Sensor collector: read Govee H5075 sensors, or simulate them | In progress |
| 2 | Storage | Planned |
| 3 | Mobile web app with login | Planned |
| 4 | Humidity incidents | Planned. Needs protection against imitated sensors first |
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

In the same task: limit how often one sensor can log "invalid data" and "valid again".
A faulty or imitated sensor that alternates between both could fill the log.

### Later

- Lock the version of the build tool (Hatchling). Today only a range is set.

## Before step 4

### Imitated sensors

Bluetooth names are no proof of identity. Someone nearby could imitate a sensor and send
false readings, or keep a missing sensor looking alive.

Goal: decide how to detect and handle this, and build it, before readings can create
incidents. Step 4 must not start earlier.

### Repeated readings

If Linux passes on an old reading together with other new manufacturer data of the same
sensor, the reading looks new and could hide a silent sensor. According to its source code,
BlueZ 5.82 clears the old data first with our settings, so this should not happen. The
Product Owner accepted this limit for step 1.

Goal: check with the real sensors and the BlueZ version on the Pi whether this happens, and
whether humidity incidents need protection against it.

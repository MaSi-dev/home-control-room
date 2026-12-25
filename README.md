# home-control-room

Smart home control room on a Raspberry Pi 5, with ITSM processes and human-approved AI.

**Status:** step 1 of the [roadmap](docs/roadmap.md). The first component reads Govee
H5075 temperature and humidity sensors. The project rules are in [AGENTS.md](AGENTS.md).

## Try it without a Pi

You need [uv](https://docs.astral.sh/uv/getting-started/installation/). It installs
Python 3.13 if it is missing.

```sh
uv sync
uv run govee-collector --simulate
```

The first lines appear after 60 seconds. Press Ctrl+C to stop.

## Read real sensors

1. On a Raspberry Pi with Bluetooth turned on, install uv 0.14.0 or newer, clone this repository and
   install the collector:

   ```sh
   uv sync --locked --no-dev
   ```

2. Find the names of your sensors. They look like `GVH5075_AB12`:

   ```sh
   bluetoothctl --timeout 20 scan le | grep GVH5075
   ```

3. Create your private config file and enter your sensors and rooms:

   ```sh
   cp config.example.yaml config.local.yaml
   ```

   A sensor is matched by the end of its name, so `"AB12"` works too. Git ignores
   `config.local.yaml`. Never commit real sensor names.

4. Start the collector:

   ```sh
   uv run --no-dev govee-collector
   ```

   Press Ctrl+C to stop. To run it all the time, [install the service](#run-as-a-service).

Real sensors need Linux with BlueZ, as on the Pi. The collector uses active Bluetooth
scanning. It never connects to or pairs with a sensor.

### Check the reception

Add `--debug` to see every 60 seconds how many new advertisements each room received.
The messages contain no sensor names or addresses:

```text
DEBUG bedroom: 28 new advertisements in 60 s, last one 1.4 s ago
DEBUG bathroom: 0 new advertisements in 60 s, last one 95.0 s ago
```

If you take the batteries out of a sensor, its count must drop to 0 and the seconds must
keep growing. At most one more line is printed for its room, for the minute in which it
stopped.

### Known limits

- In the first 60 seconds after the start, the first signal of each sensor is skipped. It
  could be a leftover from before the start.
- If Linux passes on an old reading together with other new manufacturer data of the same
  sensor, the reading counts as new. This could hide that a sensor stopped sending
  readings. It should not happen with BlueZ 5.82: according to its source code, it clears
  the old data first with our settings. This is not confirmed with real sensors yet. A
  sensor without power sends nothing, so it is noticed.
- Bluetooth names are no proof of identity. Someone nearby could imitate a sensor.
- If Bluetooth fails, the collector ends with an error and does not repair itself. The
  [service](#run-as-a-service) starts it again.

## Run as a service

The service starts when the Pi starts, and 10 seconds after each error, without a limit. It
needs Debian 13 or Raspberry Pi OS based on it, with Python 3.13 from the system.

### Install

1. **Stop the collector that you started by hand**, with Ctrl+C. Two collectors at the same
   time would print everything twice and could disturb each other's Bluetooth scan.
2. Follow steps 1 to 3 of [Read real sensors](#read-real-sensors).
3. Install and start the service. Run the script as your normal user, without `sudo`. It
   asks for your password if a step needs it:

   ```sh
   deploy/govee-service.sh install
   ```

The script copies your `config.local.yaml` only once. After that, the service uses the copy:

```sh
sudo nano /etc/home-control-room/config.local.yaml
sudo systemctl restart govee-collector
```

If the config file is wrong, the service stops and does not try again until you restart it.

### Everyday commands

| Task | Command |
|---|---|
| Is it running? | `systemctl status govee-collector` |
| Readings and warnings, live | `sudo journalctl --namespace=govee-collector -f` |
| Only today | `sudo journalctl --namespace=govee-collector --since today` |
| Also starts, stops and restarts | `sudo journalctl --namespace=+govee-collector -u govee-collector` |
| Stop until the next start of the Pi | `sudo systemctl stop govee-collector` |
| Start again | `sudo systemctl start govee-collector` |
| Stop, and do not start with the Pi | `sudo systemctl disable --now govee-collector` |

Stop the service before you start a collector by hand, for example with `--debug`.

### Update

```sh
git pull
deploy/govee-service.sh install
```

The new version is built next to the running one. If the build fails, nothing changes. The
script then waits until the new version scans for sensors, and checks for 15 seconds that it
keeps running.

### Return to the previous version

If an update causes problems:

```sh
deploy/govee-service.sh rollback
```

This returns to the program, service file, D-Bus rules and log limits of the version before.
It does not change your config file. Only the last version that worked is kept. If the newer
version worked too, the same command brings it back.

### Uninstall

```sh
deploy/govee-service.sh uninstall
```

This removes the service, both versions, its user, its D-Bus rules and **its log with the
readings**. Your config file stays, and only the administrator can read it. To delete it too:

```sh
sudo rm -r /etc/home-control-room
```

### When Bluetooth fails

The collector asks BlueZ every 10 seconds whether it is still scanning. It ends with an
error, and the service starts it again, if:

- the Bluetooth service stopped, restarted or does not answer,
- the scan ended, for example because Bluetooth was turned off,
- no Bluetooth device at all sent data for 15 minutes. BlueZ 5.82 has a known error
  ([#807](https://github.com/bluez/bluez/issues/807)) where a scan seems to run but finds
  nothing.

After a restart of Bluetooth, new readings arrive after about 80 seconds. The collector never
starts a Bluetooth service that you stopped.

### Permissions

The service has its own user, `govee-collector`, without a password or login. It has no
administrator rights and no network access. It sees no files in `/home` and can write only
temporary files of its own.
It uses the Python of the system, not one from uv.

The local connection to BlueZ still works. It uses D-Bus, a message service inside the Pi.
Debian allows every user to use all functions of BlueZ, also connecting and pairing.
[Our rules](deploy/govee-collector.dbus.conf) allow this user only:

| Function | Needed to |
|---|---|
| `Hello`, `AddMatch`, `RemoveMatch` of D-Bus | log in and choose which signals to receive |
| `GetManagedObjects` | read the list of adapters and received devices |
| `SetDiscoveryFilter`, `StartDiscovery`, `StopDiscovery` | start and stop an active scan |
| Signals from BlueZ and D-Bus | receive the data of the sensors. It cannot send signals |

So even a faulty collector cannot connect or pair.

| Place | Content |
|---|---|
| `/opt/home-control-room/` | the current and the previous version |
| `/etc/home-control-room/config.local.yaml` | your config file |
| `/etc/systemd/system/govee-collector.service` | the service |
| `/etc/dbus-1/system.d/govee-collector.conf` | the D-Bus rules |
| `/etc/systemd/journald@govee-collector.conf` | the log limits |

### How long readings are kept

The service has its own log, apart from the log of the system. A new log file starts each
day, and files older than 7 days are deleted, so readings are kept for up to 8 days. The log
is limited to about 50 MB: systemd deletes old files, but never the one it is writing to. These limits do not affect other services.

## Output

One JSON line per sensor every 60 seconds on stdout:

```json
{"time": "2030-01-01T00:00:58Z", "room": "bedroom", "temperature": 20.5, "humidity": 14.9, "battery": 100, "rssi": -61}
```

| Field | Meaning |
|---|---|
| `time` | When the reading was received, in UTC |
| `temperature` | °C |
| `humidity` | % relative humidity |
| `battery` | % |
| `rssi` | Signal strength in dBm |

A sensor with stable values still prints a line every 60 seconds. There is no line only
if no valid advertisement arrived since the last one.

Messages go to stderr:

- A sensor is silent for 10 minutes, or was never seen within 10 minutes after the
  start. This is logged once per silent period, and again when the sensor is back.
- A sensor sends invalid data or reports an error, and again after 10 minutes without
  invalid data.
- With `--debug`: the reception per room, see above.

## Web app

The web app in [web/](web) shows the rooms, and admins manage users in it. It is in English and
German, works on phones and computers, and can be installed. Why it is built this way is in
[decision 0003](docs/decisions/0003-web-app.md).

You need Node.js 24.24.0 or newer, and Google Chrome for the browser tests.

```sh
cd web
npm ci --ignore-scripts
npm run dev
```

This starts the app with invented rooms and users. The backend is not needed: a mock in
[web/mock/](web/mock) follows [docs/api.md](docs/api.md). Log in as `alex` (admin), `sam`
(resident) or `kim` (with a temporary password). The passwords are in
[web/mock/api.ts](web/mock/api.ts) and work only there.

| Task | Command |
|---|---|
| All checks, like in GitHub Actions | `npm run check` |
| Unit tests | `npm test` |
| Build to `web/dist` | `npm run build` |
| Show the build with invented data and the real security policy | `npm run preview` |
| Browser tests of the build | `npm run test:e2e` |
| Correct the formatting | `npm run format` |
| Draw the icons again | `npm run icons` |

The basic browser tests also run against a real backend. They change nothing there, and leave no
files behind, because these would contain the password and the session:

```sh
HCR_BASE_URL=http://localhost:8000 HCR_USERNAME=alex HCR_PASSWORD=... npm run test:e2e
```

## Development

```sh
uv run ruff check .
uv run ruff format --check .
uv run pytest
```

This repository is public, and everything that was pushed once stays public. Turn on the search
for private data before each push, once per clone:

```sh
git config core.hooksPath .githooks
```

It finds typical patterns only, so still look at your changes yourself. Passwords in tests must
contain the word `invented`, and invented readings use the years from 2029 to 2039.

Some tests need `dbus-daemon` and are skipped without it. On a Mac, set `DBUS_DAEMON` to its
path. They use a private D-Bus and a fake BlueZ service, never real Bluetooth.

GitHub Actions runs the same checks for every pull request. It also installs, updates, rolls
back and uninstalls the service on a throwaway Debian 13 system
([test](tests/deploy/test_service.sh)). Never run that test on your Pi.

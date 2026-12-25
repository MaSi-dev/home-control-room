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
- The collector may not recover if the Bluetooth service restarts. Restart it in this case.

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
- A sensor sends invalid data or reports an error.

- With `--debug`: the reception per room, see above.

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

GitHub Actions runs the same checks for every pull request.

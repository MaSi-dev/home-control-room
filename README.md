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

1. On a Raspberry Pi with Bluetooth turned on, install uv, clone this repository and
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

The collector uses active Bluetooth scanning. It never connects to or pairs with a sensor.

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

## Development

```sh
uv run ruff check .
uv run ruff format --check .
uv run pytest
```

GitHub Actions runs the same checks for every pull request.

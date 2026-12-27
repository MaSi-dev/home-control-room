"""Follow the thermostats, and report the state of each room once a minute.

A thread talks to the controller, because the client waits for its answers. It asks for all values
at the start, after each problem and once an hour. In between, the controller only sends what has
changed. The main program takes the latest values from the thread and sends them to the broker.
"""

import asyncio
import contextlib
import json
import logging
import math
import re
import threading
import time
import traceback
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from home_control_room.collectors.bosch.client import (
    DEVICES,
    SERVICES,
    Client,
    SubscriptionEnded,
)
from home_control_room.collectors.bosch.connection import ControllerError
from home_control_room.collectors.publisher import Publisher
from home_control_room.mqtt import TARGET_TEMPERATURES

REPORT_INTERVAL = 60.0  # seconds
READ_INTERVAL = 3600.0  # seconds
PAUSE = 1.0  # seconds between two questions, also if there is always something new
RETRY_DELAY = 5.0  # seconds; doubled after each attempt that fails
MAX_RETRY_DELAY = 300.0  # seconds
STOP_TIMEOUT = 5.0  # seconds
CHECK_INTERVAL = 1.0  # seconds

# The health check of the container looks at the age of this file.
HEALTHY_FILE = Path("/tmp/healthy")  # noqa: S108 - a private folder in the container
HEALTHY_INTERVAL = 30.0  # seconds

# The services of the controller that we use: the name of the value, and its lowest and highest
# possible value.
TARGET, TEMPERATURE, VALVE = "RoomClimateControl", "TemperatureLevel", "ValveTappet"
VALUES = {
    TARGET: ("setpointTemperature", *TARGET_TEMPERATURES),
    TEMPERATURE: ("temperature", -50, 100),
    VALVE: ("position", 0, 100),
}

# The models of thermostats begin like this. Nobody promises that each of them reports its own
# temperature, and other devices do that too, for example smoke detectors.
THERMOSTATS = ("TRV", "THB", "BWTH", "RTH")

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class RoomHeating:
    temperature: float  # °C
    target_temperature: float | None  # °C
    valve_position: int | None  # %, of the valve that is open the most


@dataclass(frozen=True, slots=True)
class Snapshot:
    time: datetime  # when the controller confirmed the values
    rooms: Mapping[str, RoomHeating]


@dataclass(frozen=True, slots=True)
class _Device:
    """A thermostat, or the control of a room.

    The controller has a control for each heated room, next to the thermostats. It keeps the last
    temperature if no thermostat of the room can be reached.
    """

    room: str
    is_control: bool
    is_available: bool


class Home:
    """What the controller has told us, without everything that we do not need."""

    def __init__(self, rooms: Mapping[str, str]) -> None:
        """`rooms` contains our name for the ID of each room. Others are ignored."""
        self._rooms = rooms
        self._devices: dict[str, _Device] = {}
        self._values: dict[tuple[str, str], float | None] = {}  # by device and service
        self._outdated: set[str] = set()  # rooms whose devices have changed

    @property
    def is_outdated(self) -> bool:
        """Whether everything must be read again.

        The control of a room keeps a temperature while nobody measures it. So after each change of
        the devices, nobody knows whether its last value is from now.
        """
        return bool(self._outdated)

    def replace(self, devices: Sequence[dict], services: Sequence[dict]) -> None:
        self._devices.clear()
        self._values.clear()
        for device in devices:
            self._apply_device(device)
        for service in services:
            self._apply_service(service)
        self._outdated.clear()

    def apply(self, event: dict) -> None:
        """Take over one change. The controller also reports a lot that we do not need."""
        if event.get("@type") == "device":
            self._apply_device(event)
        elif event.get("@type") == "DeviceServiceData":
            self._apply_service(event)
        elif event.get("@type") == "room" and event.get("deleted") is True:
            self._outdated.update(room for room in self._rooms if room == event.get("id"))

    def _apply_device(self, device: dict) -> None:
        name = device.get("id")
        if not isinstance(name, str):
            return
        known, new = self._devices.pop(name, None), self._heating_device(device)
        if new:
            self._devices[name] = new
        # Also if a thermostat only can or cannot be reached any more.
        if known != new:
            self._outdated.update(device.room for device in (known, new) if device)

    def _heating_device(self, device: dict) -> _Device | None:
        """Return what we need of a device, or None if it does not heat one of our rooms."""
        room = device.get("roomId")
        if device.get("deleted") is True or not isinstance(room, str) or room not in self._rooms:
            return None
        services = device.get("deviceServiceIds")
        services = services if isinstance(services, list) else []
        is_control = TARGET in services
        is_thermostat = VALVE in services or str(device.get("deviceModel")).startswith(THERMOSTATS)
        if not is_control and not is_thermostat:
            return None
        return _Device(room, is_control, device.get("status") == "AVAILABLE")

    def _apply_service(self, service: dict) -> None:
        device, name = service.get("deviceId"), service.get("id")
        if not isinstance(device, str) or not isinstance(name, str) or name not in VALUES:
            return
        if service.get("deleted") is True:
            self._values.pop((device, name), None)
        elif isinstance(state := service.get("state"), dict):
            key, lowest, highest = VALUES[name]
            self._values[device, name] = _number(state.get(key), lowest, highest)

    def rooms(self) -> dict[str, RoomHeating]:
        """Return the rooms with a temperature from now. Target and valves may be unknown."""
        found = {}
        for room, our_name in self._rooms.items():
            available = {
                name: device.is_control
                for name, device in self._devices.items()
                if device.room == room and device.is_available
            }
            control = next((name for name, is_control in available.items() if is_control), None)
            thermostats = [name for name, is_control in available.items() if not is_control]
            if room in self._outdated or control is None or not thermostats:
                continue
            temperature = self._values.get((control, TEMPERATURE))
            if temperature is None:
                continue
            target = self._values.get((control, TARGET))
            valves = [self._values.get((name, VALVE)) for name in thermostats]
            position = max((valve for valve in valves if valve is not None), default=None)
            found[our_name] = RoomHeating(
                round(temperature, 1),
                None if target is None else round(target, 1),
                None if position is None else round(position),
            )
        return found


def _number(value: object, lowest: float, highest: float) -> float | None:
    # The documentation of Bosch says that the target temperature is text, for example "21.5".
    if isinstance(value, str) and re.fullmatch(r"-?[0-9]{1,3}(\.[0-9]{1,3})?", value):
        value = float(value)
    # Python counts True and False as numbers, and reads NaN from JSON.
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    return value if lowest <= value <= highest else None


class Follower:
    """The thread that talks to the controller. `latest` is what it knows."""

    def __init__(
        self,
        client: Client,
        rooms: Mapping[str, str],
        *,
        utc_now: Callable[[], datetime] = lambda: datetime.now(UTC),
        monotonic: Callable[[], float] = time.monotonic,
        pause: float = PAUSE,
        retry_delay: float = RETRY_DELAY,
    ) -> None:
        self.latest: Snapshot | None = None
        self._client = client
        self._home = Home(rooms)
        self._rooms = frozenset(rooms.values())
        self._utc_now = utc_now
        self._monotonic = monotonic
        self._pause = pause
        self._retry_delay = retry_delay
        self._subscription: str | None = None
        self._works = False  # the current session has delivered something
        self._outage: str | None = None  # logged once, not on each attempt
        self._missing: frozenset[str] = frozenset()
        self._stop = threading.Event()
        # A daemon, so that a controller that does not answer never holds up the end.
        self._thread = threading.Thread(target=self._run, name="bosch", daemon=True)

    def start(self) -> None:
        self._thread.start()

    @property
    def is_running(self) -> bool:
        return self._thread.is_alive()

    def stop(self) -> None:
        """End the thread, also while it waits for the controller."""
        self._stop.set()
        self._client.interrupt()
        self._thread.join(STOP_TIMEOUT)

    def _run(self) -> None:
        try:
            self._follow()
        except Exception as error:
            # The full text could contain names or IDs from the controller.
            place = traceback.extract_tb(error.__traceback__)[-1]
            logger.error(
                "unexpected error: %s in %s, line %d",
                type(error).__name__,
                Path(place.filename).name,
                place.lineno,
            )
        finally:
            self._client.close()

    def _follow(self) -> None:
        delay = self._retry_delay
        while not self._stop.is_set():
            self._works = False
            try:
                self._session()
            except SubscriptionEnded:
                # Normal after a day, or after a restart of the controller.
                logger.info("the controller has ended the subscription. Starting a new one")
                self._subscription = None
            except ControllerError as error:
                if not self._stop.is_set():
                    self._report_outage(str(error))
            if self._works:
                delay = self._retry_delay
            self._stop.wait(delay)
            delay = min(2 * delay, MAX_RETRY_DELAY)
        self._unsubscribe()

    def _session(self) -> None:
        """Read everything, then follow the changes until something fails."""
        # The controller should not collect news for a subscription that nobody uses any more.
        self._unsubscribe()
        # Before the values are read, so that no change in between gets lost.
        self._subscription = self._client.subscribe()
        next_read = self._monotonic()
        while not self._stop.is_set():
            if self._monotonic() >= next_read:
                self._home.replace(self._client.read(DEVICES), self._client.read(SERVICES))
                next_read = self._monotonic() + READ_INTERVAL
                self._confirm()
            for event in self._client.poll(self._subscription):
                self._home.apply(event)
            if self._home.is_outdated:
                next_read = self._monotonic()  # after the pause
            else:
                self._confirm()
            self._stop.wait(self._pause)

    def _confirm(self) -> None:
        """The controller has just answered, so all values are right at this moment."""
        rooms = self._home.rooms()
        self.latest = Snapshot(self._utc_now(), rooms)
        if not self._works:
            self._works = True
            self._outage = None
            logger.info("connected to the controller, following %d rooms", len(self._rooms))
        missing = self._rooms - rooms.keys()
        for room in sorted(missing - self._missing):
            logger.warning("%s: the controller has no current temperature", room)
        for room in sorted(self._missing - missing):
            logger.info("%s: the temperature is back", room)
        self._missing = missing

    def _unsubscribe(self) -> None:
        if self._subscription is not None:
            with contextlib.suppress(ControllerError):  # the controller forgets it by itself
                self._client.unsubscribe(self._subscription)
            self._subscription = None

    def _report_outage(self, reason: str) -> None:
        if self._outage != reason:
            self._outage = reason
            logger.warning("no values from the controller, trying again: %s", reason)


class Reporter:
    """Turns the latest values into messages."""

    def __init__(self, publish: Callable[[str], None], *, interval: float = REPORT_INTERVAL):
        self._publish = publish
        self._interval = interval
        self._next = -math.inf
        self._sent: datetime | None = None

    def report(self, latest: Snapshot | None, now: float) -> None:
        """Send one message for each room, at most once in each interval.

        Nothing is sent if the controller did not confirm the values since the last time. So the
        web app shows after some minutes that they are old.
        """
        if latest is None or latest.time == self._sent or now < self._next:
            return
        self._next = now + self._interval
        self._sent = latest.time
        for room, heating in latest.rooms.items():
            document = {
                "time": latest.time.isoformat(timespec="seconds").replace("+00:00", "Z"),
                "room": room,
                "temperature": heating.temperature,
                "target_temperature": heating.target_temperature,
                "valve_position": heating.valve_position,
            }
            self._publish(json.dumps(document, ensure_ascii=False))


async def run(
    follower: Follower,
    publisher: Publisher,
    stop: asyncio.Event,
    *,
    interval: float = REPORT_INTERVAL,
    healthy_file: Path = HEALTHY_FILE,
) -> bool:
    """Collect until `stop` is set. Return False if the thread ended by itself."""
    reporter = Reporter(publisher.publish, interval=interval)
    next_sign = -math.inf
    async with publisher:
        follower.start()
        try:
            while not stop.is_set() and follower.is_running:
                publisher.check()
                now = time.monotonic()
                reporter.report(follower.latest, now)
                # A controller that is switched off is no fault of this program.
                if publisher.connected and now >= next_sign:
                    healthy_file.touch()  # noqa: ASYNC240 - in memory, so this never waits
                    next_sign = now + HEALTHY_INTERVAL
                with contextlib.suppress(TimeoutError):
                    await asyncio.wait_for(stop.wait(), CHECK_INTERVAL)
            return stop.is_set()
        finally:
            await asyncio.to_thread(follower.stop)
            healthy_file.unlink(missing_ok=True)  # noqa: ASYNC240

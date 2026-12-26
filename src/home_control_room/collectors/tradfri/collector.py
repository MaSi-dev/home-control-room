"""Ask for the state of each chosen light once a minute, and report it.

The gateway is a small computer. So there is one question after the other, on one connection. If
something fails, nothing is reported, and the web app shows after some minutes that the last state
is old. The log never contains the state or the name of a light, because this shows the habits of
the people at home.
"""

import asyncio
import contextlib
import json
import logging
import math
import traceback
from collections.abc import Callable, Mapping
from datetime import UTC, datetime
from pathlib import Path

from home_control_room.collectors.publisher import Publisher
from home_control_room.collectors.tradfri.client import Client
from home_control_room.collectors.tradfri.dtls import GatewayError, KeyRefused
from home_control_room.collectors.tradfri.lights import LightState, read_state
from home_control_room.collectors.tradfri.settings import PAIR_AGAIN, ChosenLight

REPORT_INTERVAL = 60.0  # seconds
PAUSE = 1.0  # seconds; at least this long between two rounds
RETRY_DELAY = 5.0  # seconds; doubled after each attempt that fails
MAX_RETRY_DELAY = 300.0  # seconds
CHECK_INTERVAL = 1.0  # seconds

# The health check of the container looks at the age of this file.
HEALTHY_FILE = Path("/tmp/healthy")  # noqa: S108 - a private folder in the container
HEALTHY_INTERVAL = 30.0  # seconds

logger = logging.getLogger(__name__)


class Collector:
    def __init__(
        self,
        client: Client,
        lights: Mapping[int, ChosenLight],
        publish: Callable[[str], None],
        *,
        utc_now: Callable[[], datetime] = lambda: datetime.now(UTC),
        interval: float = REPORT_INTERVAL,
        pause: float = PAUSE,
        retry_delay: float = RETRY_DELAY,
    ) -> None:
        self._client = client
        self._lights = lights
        self._publish = publish
        self._utc_now = utc_now
        self._interval = interval
        self._pause = pause
        self._retry_delay = retry_delay
        self._works = False
        self._outage: str | None = None  # logged once, not on each attempt
        self._without_state = 0

    async def follow(self) -> None:
        """Report until somebody cancels this."""
        loop = asyncio.get_running_loop()
        delay = self._retry_delay
        try:
            while True:
                start = loop.time()
                try:
                    messages = await self._read()
                except GatewayError as error:
                    self._report_outage(error)
                    await asyncio.sleep(delay)
                    delay = min(2 * delay, MAX_RETRY_DELAY)
                    continue
                for message in messages:
                    self._publish(message)
                delay = self._retry_delay
                await asyncio.sleep(max(start + self._interval - loop.time(), self._pause))
        finally:
            self._client.close()

    async def _read(self) -> list[str]:
        """Return one message for each light, but only if the gateway has answered everything."""
        known = set(await self._client.device_ids())
        messages = []
        for number, light in self._lights.items():
            # None: the gateway no longer has it, or the answer does not say the state.
            device = await self._client.device(number) if number in known else None
            state = read_state(device) if device is not None else None
            if state is not None:
                messages.append(self._message(light, state))
        self._report_success(len(self._lights) - len(messages))
        return messages

    def _message(self, light: ChosenLight, state: LightState) -> str:
        document = {
            # With milliseconds, so that no two messages look like the same one twice.
            "time": self._utc_now().isoformat(timespec="milliseconds").replace("+00:00", "Z"),
            "room": light.room,
            "light": light.name,
            "on": state.is_on,
            "brightness": state.brightness,
            "reachable": state.is_reachable,
        }
        return json.dumps(document, ensure_ascii=False)

    def _report_success(self, without_state: int) -> None:
        if not self._works:
            self._works = True
            self._outage = None
            logger.info("connected to the gateway, following %d lights", len(self._lights))
        if without_state > self._without_state:
            logger.warning(
                "the gateway tells no state for %d of the lights. Perhaps they were removed or "
                "added again. To choose the lights again, %s",
                without_state,
                PAIR_AGAIN[0].lower() + PAIR_AGAIN[1:],
            )
        self._without_state = without_state

    def _report_outage(self, error: GatewayError) -> None:
        self._works = False
        reason = str(error)
        if isinstance(error, KeyRefused):
            reason += (
                ". It forgets a key that was not used for about 6 weeks, or after a reset. If this "
                f"does not end by itself, pair again. {PAIR_AGAIN}"
            )
        if self._outage != reason:
            self._outage = reason
            logger.warning("no state of the lights, trying again: %s", reason)


async def run(
    collector: Collector,
    publisher: Publisher,
    stop: asyncio.Event,
    *,
    healthy_file: Path = HEALTHY_FILE,
) -> bool:
    """Collect until `stop` is set. Return False if the collector ended by itself."""
    next_sign = -math.inf
    loop = asyncio.get_running_loop()
    async with publisher:
        following = asyncio.create_task(collector.follow())
        try:
            while not stop.is_set() and not following.done():
                publisher.check()
                # A gateway that is switched off is no fault of this program.
                if publisher.connected and loop.time() >= next_sign:
                    healthy_file.touch()  # noqa: ASYNC240 - in memory, so this never waits
                    next_sign = loop.time() + HEALTHY_INTERVAL
                with contextlib.suppress(TimeoutError):
                    await asyncio.wait_for(stop.wait(), CHECK_INTERVAL)
            if following.done():
                _log_unexpected(following.exception())
                return False
            return True
        finally:
            following.cancel()
            await asyncio.gather(following, return_exceptions=True)
            healthy_file.unlink(missing_ok=True)  # noqa: ASYNC240


def _log_unexpected(error: BaseException) -> None:
    # The full text could contain names from the gateway.
    place = traceback.extract_tb(error.__traceback__)[-1]
    logger.error(
        "unexpected error: %s in %s, line %d",
        type(error).__name__,
        Path(place.filename).name,
        place.lineno,
    )

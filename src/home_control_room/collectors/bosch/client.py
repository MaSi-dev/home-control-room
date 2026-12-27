"""Read from the controller. Nothing here can change a device.

The controller has no rights only for reading: with our key, it would also accept changes. So
`ALLOWED` is the complete list of what this program can send. The only POST requests are those of
long polling. They ask for news, and the controller answers as soon as something happens.
"""

from pathlib import Path

from home_control_room.collectors.bosch.connection import (
    ROOT,
    ClientFiles,
    Connection,
    ControllerError,
)
from home_control_room.collectors.bosch.settings import Settings

PORT = 8444
API = "/smarthome"
ROOMS = f"{API}/rooms"
DEVICES = f"{API}/devices"
SERVICES = f"{API}/services"
LONG_POLLING = "/remote/json-rpc"
ALLOWED = frozenset({("GET", ROOMS), ("GET", DEVICES), ("GET", SERVICES), ("POST", LONG_POLLING)})
SUBSCRIBE, POLL, UNSUBSCRIBE = "RE/subscribe", "RE/longPoll", "RE/unsubscribe"
ALLOWED_CALLS = frozenset({SUBSCRIBE, POLL, UNSUBSCRIBE})

# Not the newest version, because an older controller could refuse it, see decision 0012.
HEADERS = {"api-version": "3.2"}
TIMEOUT = 20.0  # seconds
POLL_TIME = 30  # seconds; the controller then answers without news
UNSUBSCRIBE_TIMEOUT = 3.0  # seconds; this must not hold up the end of the program
NO_SUBSCRIPTION = -32001


class SubscriptionEnded(ControllerError):
    """The controller forgets each subscription after a day, or 5 minutes without a question."""


class Client:
    def __init__(
        self, settings: Settings, files: ClientFiles, *, port: int = PORT, root: Path = ROOT
    ) -> None:
        """Only the simulator has another port and another certificate authority."""
        self._connection = Connection(
            settings.address,
            port,
            files,
            controller_id=settings.controller_id,
            allowed=ALLOWED,
            root=root,
        )

    def read(self, path: str) -> list[dict]:
        """Return all rooms, devices or services."""
        answer = self._connection.request("GET", path, headers=HEADERS, timeout=TIMEOUT)
        return _objects(answer)

    def subscribe(self) -> str:
        """Ask for news about everything, and return the ID for `poll`."""
        subscription = self._call(SUBSCRIBE, ["com/bosch/sh/remote/*", None], TIMEOUT)
        if not isinstance(subscription, str):
            raise ControllerError("its answer is not valid")
        return subscription

    def poll(self, subscription: str) -> list[dict]:
        """Wait for news. Return them, or nothing if nothing happened for a while.

        The controller gives each news only once. After an error, some may be lost for ever, so the
        caller must read everything again.
        """
        news = self._call(POLL, [subscription, POLL_TIME], POLL_TIME + TIMEOUT)
        return [] if news is None else _objects(news)

    def unsubscribe(self, subscription: str) -> None:
        self._call(UNSUBSCRIBE, [subscription], UNSUBSCRIBE_TIMEOUT)

    def _call(self, method: str, parameters: list, timeout: float) -> object:
        if method not in ALLOWED_CALLS:
            raise ValueError("this call is not in the list of allowed ones")
        call = [{"jsonrpc": "2.0", "method": method, "params": parameters}]
        answer = self._connection.request(
            "POST", LONG_POLLING, call, headers=HEADERS, timeout=timeout, repeat=method != POLL
        )
        # A list with one answer, because the question was a list too.
        if isinstance(answer, list) and len(answer) == 1:
            (answer,) = answer
        if not isinstance(answer, dict):
            raise ControllerError("its answer is not valid")
        if "error" in answer:
            error = answer["error"]
            if isinstance(error, dict) and error.get("code") == NO_SUBSCRIPTION:
                raise SubscriptionEnded("the subscription has ended")
            raise ControllerError("it refused a call of long polling")
        if "result" not in answer:  # this is not the same as no news
            raise ControllerError("its answer is not valid")
        return answer["result"]

    def interrupt(self) -> None:
        self._connection.interrupt()

    def close(self) -> None:
        self._connection.close()


def _objects(answer: object) -> list[dict]:
    if not isinstance(answer, list):
        raise ControllerError("its answer is not valid")
    return [item for item in answer if isinstance(item, dict)]

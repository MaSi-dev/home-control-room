"""Notice when BlueZ no longer scans for us.

bleak keeps waiting quietly if the Bluetooth service restarts or its scan ends. This
module asks BlueZ regularly over the local D-Bus. It only uses GetManagedObjects, which
bleak needs too, so it needs no extra D-Bus rights.
"""

import asyncio
import time
from collections.abc import Callable

from bleak.backends.bluezdbus import manager as bleak_manager
from bleak.exc import BleakDBusError
from dbus_fast import BusType, Message, MessageFlag, MessageType
from dbus_fast.aio import MessageBus

CHECK_INTERVAL = 10.0  # seconds
ANSWER_TIMEOUT = 10.0  # seconds
# BlueZ 5.82 can report a running scan that finds nothing (bluez issue 807, fixed in 5.88).
# So data from any Bluetooth device must arrive within this time. It is longer than the
# limit for silent sensors, so that their warnings always come first.
SIGNAL_LIMIT = 900.0  # seconds


class PassiveBus(MessageBus):
    """A D-Bus connection that never starts a service by calling it.

    systemd is responsible for that, and someone may have stopped Bluetooth on purpose.
    """

    async def call(self, msg: Message) -> Message | None:
        msg.flags |= MessageFlag.NO_AUTOSTART
        return await super().call(msg)


def keep_bleak_passive() -> None:
    """Let bleak use our connection. It would start BlueZ again, for example to end a scan."""
    bleak_manager.MessageBus = PassiveBus


class BlueZMonitor:
    def __init__(self, monotonic: Callable[[], float] = time.monotonic) -> None:
        self._monotonic = monotonic
        self._last_signal = monotonic()
        self._bus = PassiveBus(bus_type=BusType.SYSTEM)
        self._owner: str | None = None
        self.service_gone = False

    async def connect(self) -> None:
        """Connect and remember which BlueZ process is running. Call this before the scan."""
        await self._bus.connect()
        reply = await self._ask()
        if reply.message_type is not MessageType.METHOD_RETURN:
            raise BleakDBusError(reply.error_name, reply.body)
        self._owner = reply.sender

    def signal_received(self) -> None:
        """Note that data from any Bluetooth device has arrived."""
        self._last_signal = self._monotonic()

    async def wait_until_lost(self) -> str:
        """Return the reason as soon as the scan is lost."""
        idle_checks = 0
        while True:
            await asyncio.sleep(CHECK_INTERVAL)
            try:
                reply = await self._ask()
            except TimeoutError:
                return "the Bluetooth service does not answer"
            except (OSError, EOFError):
                self.service_gone = True
                return "the connection to the Bluetooth service was lost"
            if reply.message_type is not MessageType.METHOD_RETURN:
                self.service_gone = True
                return "the Bluetooth service has stopped"
            if reply.sender != self._owner:
                self.service_gone = True
                return "the Bluetooth service was restarted"
            idle_checks = 0 if _is_scanning(reply) else idle_checks + 1
            if idle_checks == 2:  # twice, to allow for a short change of state
                return "the Bluetooth scan has stopped"
            if self._monotonic() - self._last_signal >= SIGNAL_LIMIT:
                return f"no data from any Bluetooth device for {SIGNAL_LIMIT / 60:g} minutes"

    def close(self) -> None:
        self._bus.disconnect()

    async def _ask(self) -> Message:
        async with asyncio.timeout(ANSWER_TIMEOUT):
            reply = await self._bus.call(
                Message(
                    destination="org.bluez",
                    path="/",
                    interface="org.freedesktop.DBus.ObjectManager",
                    member="GetManagedObjects",
                )
            )
        if reply is None:
            raise ConnectionError
        return reply


def _is_scanning(reply: Message) -> bool:
    for interfaces in reply.body[0].values():
        scanning = interfaces.get("org.bluez.Adapter1", {}).get("Discovering")
        if scanning is not None and scanning.value:
            return True
    return False

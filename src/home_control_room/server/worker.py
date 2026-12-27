"""Store the readings from the MQTT broker in the database, and delete old ones. Once a minute,
compare them with the limits of the rooms, which opens and closes tickets. This happens in small
steps, so that no message waits long.

A message is confirmed only after it is in the database. Until then the broker keeps it, also
while this program or the database does not run. So nothing has to be kept in memory here:
after each problem, the worker drops both connections and starts again.

While deploy/server.sh checks a new version or a restored backup, HCR_CLOSED is set. Then the
worker connects as always, but it confirms and stores nothing. So no reading gets lost if the script
goes back.

It always connects to the broker first. A new broker keeps messages only after the worker has
subscribed once, so this must also work without a database.
"""

import logging
import os
import signal
import sys
import threading
import time
from collections import deque
from collections.abc import Callable, Iterator, Mapping
from contextlib import AbstractContextManager, contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path

import psycopg
from paho.mqtt.client import Client, MQTTMessage, error_string

from home_control_room.mqtt import (
    ALL_HEATING,
    ALL_LIGHTS,
    ALL_READINGS,
    HEATING,
    LIGHTS,
    REJECTED,
    BrokerSettings,
    SettingsError,
    create_client,
    load_broker_settings,
)
from home_control_room.server.database import connection_options
from home_control_room.server.readings import (
    MAX_FUTURE,
    InvalidMessage,
    LightReading,
    Message,
    Rejection,
    WrongTimes,
    parse,
    parse_heating,
    parse_light,
    parse_rejection,
    problem_with_time,
)
from home_control_room.server.store import ReadingStore

DEFAULT_RETENTION_DAYS = 365
MIN_RETENTION_DAYS = 31  # the charts show up to 30 days
MAX_RETENTION_DAYS = 36_500

# The health check of the container looks at the age of this file.
HEALTHY_FILE = Path("/tmp/healthy")  # noqa: S108 - a private folder in the container
CHECK_INTERVAL = 30.0  # seconds
HUMIDITY_INTERVAL = 60.0  # seconds
MARKING_INTERVAL = 1.0  # seconds between two tries, if the first one fails
CLEANUP_INTERVAL = 24 * 3600.0  # seconds
STEADY_TIME = 3600.0  # seconds without a change of the clock before it is trusted
MAX_CLOCK_CHANGE = 60.0  # seconds; smaller corrections are normal
SUBSCRIBE_TIMEOUT = 30.0  # seconds
MAX_BATCH = 100  # messages in one transaction
MAX_KNOWN_LIGHTS = 10_000  # messages; with 10 lights, these are about 16 hours
RECEIVE_TIMEOUT = 1.0  # seconds; also the longest delay of a clean stop
RETRY_DELAY = 1.0  # seconds; doubled after each attempt that fails
MAX_RETRY_DELAY = 30.0  # seconds

logger = logging.getLogger(__name__)


class BrokerError(Exception):
    """There is no working connection to the MQTT broker."""


class ClockWatch:
    """Notices when somebody or something sets the clock of the computer.

    With a clock that is wrong by a year, all readings would look old and be deleted. The
    monotonic clock only counts seconds and cannot be set, so both must stay in step.
    """

    def __init__(self) -> None:
        self._difference: float | None = None
        self._not_set_since = 0.0
        self._confirmed: float | None = None  # the difference for which everything is corrected

    def steady_since(self, utc: datetime, monotonic: float) -> datetime | None:
        """Return the first moment in which the clock could be trusted, because it was not set for
        a while. Call this often. After an outage, that moment can be long ago."""
        difference = utc.timestamp() - monotonic
        if self._difference is None or abs(difference - self._difference) > MAX_CLOCK_CHANGE:
            if self._difference is None:
                self._confirmed = difference
            else:
                logger.warning("the clock was set. No readings are deleted for the next hour")
            self._difference = difference
            self._not_set_since = monotonic
        trusted = monotonic - self._not_set_since - STEADY_TIME
        return utc - timedelta(seconds=trusted) if trusted >= 0 else None

    def correction(self) -> datetime | None:
        """If the clock was set since the last `confirm`, return what it said directly before."""
        if self._confirmed is None or self._difference == self._confirmed:
            return None
        return datetime.fromtimestamp(self._confirmed + self._not_set_since, UTC)

    def confirm(self) -> None:
        self._confirmed = self._difference


@dataclass(frozen=True, slots=True)
class Moment:
    """What both clocks said, and whether this can be trusted. Each round of the worker uses only
    one moment for all its decisions, because the clock can be set between any two of them."""

    utc: datetime
    monotonic: float  # seconds
    clock_is_steady: bool


class Worker:
    def __init__(
        self,
        broker: BrokerSettings,
        open_store: Callable[[], AbstractContextManager[ReadingStore]],
        *,
        retention: timedelta,
        closed: bool = False,
        healthy_file: Path = HEALTHY_FILE,
        retry_delay: float = RETRY_DELAY,
        utc_now: Callable[[], datetime] = lambda: datetime.now(UTC),
        monotonic: Callable[[], float] = time.monotonic,
    ) -> None:
        self._broker = broker
        self._open_store = open_store
        self._retention = retention
        self._closed = closed
        self._healthy_file = healthy_file
        self._retry_delay = retry_delay
        self._utc_now = utc_now
        self._monotonic = monotonic
        self._clock = ClockWatch()
        self._stop = threading.Event()
        self._subscribed = False
        self._ready = False  # both connections work
        self._outage: str | None = None  # what does not work; logged once, not on each attempt
        self._next_check = 0.0
        self._next_cleanup = 0.0
        self._next_humidity = 0.0
        self._unchecked: deque[int] = deque()  # the rooms that this round still has to check
        self._next_correction = 0.0
        # The highest humidity of each room since the clock was set, until `_correct_times` worked.
        self._highest_meanwhile: dict[str, float] = {}
        # Only between the first moment with a steady clock and the marking of the wrong times.
        self._wrong_times: WrongTimes | None = None
        self._wrong_times_forgotten = False  # since the clock is steady
        self._next_marking = 0.0
        self._marking_failed = False  # logged once, not on each attempt
        self._known_lights: dict[LightReading, None] = {}  # what was stored last, in this order

    def stop(self) -> None:
        self._stop.set()

    def run(self) -> None:
        """Work until `stop` is called. Problems with a connection never end this."""
        delay = self._retry_delay
        while not self._stop.is_set():
            try:
                self._work()
            except (psycopg.OperationalError, psycopg.InterfaceError) as error:
                self._report_outage("database", error)
            except BrokerError as error:
                self._report_outage("MQTT broker", error)
            finally:
                self._healthy_file.unlink(missing_ok=True)
            if self._ready:
                self._ready = False
                delay = self._retry_delay
            self._stop.wait(delay)
            delay = min(2 * delay, MAX_RETRY_DELAY)

    def _report_outage(self, what: str, error: Exception) -> None:
        if self._outage != what:
            self._outage = what
            reason = (str(error).splitlines() or [type(error).__name__])[0]
            logger.warning("no connection to the %s, trying again: %s", what, reason)

    def _work(self) -> None:
        messages: list[MQTTMessage] = []
        with self._session(messages) as client:
            self._wait_for_subscription(client)
            if self._stop.is_set():
                return
            with self._open_store() as store:
                self._ready = True
                self._outage = None
                self._next_check = 0.0
                if self._closed:
                    logger.info("connected, but closed: all readings stay in the broker")
                    self._only_connect(client, store, messages)
                else:
                    logger.info("connected, storing readings")
                    self._store_messages(client, store, messages)

    def _only_connect(
        self, client: Client, store: ReadingStore, messages: list[MQTTMessage]
    ) -> None:
        while not self._stop.is_set():
            self._receive(client, messages)
            messages.clear()  # not confirmed, so the broker sends them again to the next worker
            self._show_health(store, self._monotonic())

    def _store_messages(
        self, client: Client, store: ReadingStore, messages: list[MQTTMessage]
    ) -> None:
        while not self._stop.is_set():
            self._receive(client, messages)
            moment = self._look_at_the_clocks()
            self._correct_times(store, moment)
            self._forget_wrong_times(store, moment)
            if messages:
                self._save(store, messages, moment)
                for message in messages:
                    client.ack(message.mid, message.qos)
                messages.clear()
            self._maintain(store, moment)
            self._check_humidity(store, moment)

    def _look_at_the_clocks(self) -> Moment:
        utc, monotonic = self._utc_now(), self._monotonic()
        steady_since = self._clock.steady_since(utc, monotonic)
        if steady_since is None:
            self._wrong_times = None
            self._wrong_times_forgotten = False
            self._marking_failed = False
        elif self._wrong_times is None and not self._wrong_times_forgotten:
            self._wrong_times = WrongTimes(steady_since)
        return Moment(utc, monotonic, steady_since is not None)

    def _is_still_right(self, moment: Moment) -> bool:
        """Ask this directly before something is lost. If the clock was set since the moment, it
        was wrong, or is wrong now."""
        return moment.clock_is_steady and self._look_at_the_clocks().clock_is_steady

    @contextmanager
    def _session(self, messages: list[MQTTMessage]) -> Iterator[Client]:
        """Connect to the broker. It continues with the messages that were not confirmed."""
        client = create_client(self._broker, clean_session=False, manual_ack=True)
        self._refusal = None
        self._subscribed = False

        def on_connect(client, userdata, flags, reason, properties) -> None:
            if reason.is_failure:
                self._refusal = reason
            else:
                client.subscribe([(ALL_READINGS, 1), (ALL_HEATING, 1), (ALL_LIGHTS, 1)])

        def on_subscribe(client, userdata, message_id, reasons, properties) -> None:
            if any(reason.is_failure for reason in reasons):
                self._refusal = "the subscription was refused"
            else:
                self._subscribed = True

        client.on_connect = on_connect
        client.on_subscribe = on_subscribe
        client.on_message = lambda client, userdata, message: messages.append(message)
        try:
            client.reconnect()
        except OSError as error:
            raise BrokerError(error.strerror or type(error).__name__) from None
        try:
            yield client
        finally:
            client.disconnect()

    def _wait_for_subscription(self, client: Client) -> None:
        end = time.monotonic() + SUBSCRIBE_TIMEOUT
        while not self._subscribed and not self._stop.is_set():
            if time.monotonic() > end:
                raise BrokerError("no answer to the subscription")
            self._loop(client, RECEIVE_TIMEOUT)

    def _loop(self, client: Client, timeout: float) -> None:
        result = client.loop(timeout)
        if self._refusal or result:
            raise BrokerError(self._refusal or error_string(result))

    def _receive(self, client: Client, messages: list[MQTTMessage]) -> None:
        """Wait for a message, then also take those that are already there."""
        timeout = RECEIVE_TIMEOUT
        count = -1
        while count < len(messages) < MAX_BATCH:
            count = len(messages)
            self._loop(client, timeout)
            timeout = 0.0

    def _save(self, store: ReadingStore, messages: list[MQTTMessage], moment: Moment) -> None:
        """Store all valid messages. The others are logged and must not come back.

        After a start without network, the clock can be behind by days. Then right readings that
        waited in the broker seem to be from the future. So until the clock was steady for a
        while, their time is no reason to lose them. Everything that reads them ignores the
        future, and the deletion of old readings also waits for a steady clock.

        A rejection from the future is never stored, because it would hide the later ones. The
        collector sends it again as long as the problem exists.

        The state of a light that comes twice is skipped here. A wrong one was deleted, so only this
        keeps it from coming back when its time is there.
        """
        contents = []
        for message in messages:
            try:
                content = _parser(message.topic)(message.payload)
            except InvalidMessage as error:
                logger.warning("skipping an invalid message: %s", error)
                continue
            if content in self._known_lights:
                continue
            problem = problem_with_time(content, now=moment.utc, max_age=self._retention)
            contents.append((content, problem))
        # Only asked if it matters, and only once for all of them.
        skips = any(problem for _, problem in contents) and self._is_still_right(moment)
        valid = []
        for content, problem in contents:
            if problem and (skips or _hides_later_ones(content, moment)):
                logger.warning("skipping a message: %s", problem)
            else:
                valid.append(content)
        if not valid:
            return
        try:
            self._save_all(store, valid, moment)
        except (psycopg.DataError, psycopg.IntegrityError):
            self._save_one_by_one(store, valid, moment)
        self._known_lights |= dict.fromkeys(m for m in valid if isinstance(m, LightReading))
        while len(self._known_lights) > MAX_KNOWN_LIGHTS:
            del self._known_lights[next(iter(self._known_lights))]

    def _save_one_by_one(self, store: ReadingStore, valid: list[Message], moment: Moment) -> None:
        for message in valid:
            try:
                self._save_all(store, [message], moment)
            except (psycopg.DataError, psycopg.IntegrityError) as error:
                # The full text would contain the reading.
                logger.warning("the database refused a message: %s", type(error).__name__)

    def _save_all(
        self, store: ReadingStore, valid: list[Reading | Rejection], moment: Moment
    ) -> None:
        store.save(valid, now=moment.utc, wrong_times=self._wrong_times)
        if self._uncorrected(moment) is None:
            return
        for message in valid:
            # Those that waited since before the clock was set have other times.
            if isinstance(message, Reading) and (
                abs((message.measured_at - moment.utc).total_seconds()) <= MAX_CLOCK_CHANGE
            ):
                highest = self._highest_meanwhile.get(message.room, message.humidity)
                self._highest_meanwhile[message.room] = max(highest, message.humidity)

    def _maintain(self, store: ReadingStore, moment: Moment) -> None:
        """Delete old readings once a day, and show that everything works."""
        now = moment.monotonic
        if now >= self._next_cleanup and self._is_still_right(moment):
            limit = moment.utc - self._retention
            deleted = store.delete_older_than(limit)
            if deleted:
                logger.info("deleted %d old readings", deleted)
            else:
                self._next_cleanup = now + CLEANUP_INTERVAL
                if behind := store.rooms_behind(limit):
                    logger.error(
                        "%d rooms keep their old readings, because their humidity was not checked",
                        behind,
                    )
        self._show_health(store, now)

    def _show_health(self, store: ReadingStore, now: float) -> None:
        if now >= self._next_check:
            store.check()
            self._healthy_file.touch()
            self._next_check = now + CHECK_INTERVAL

    def _uncorrected(self, moment: Moment) -> datetime | None:
        """Return what the clock said before it was set if `_correct_times` did not work since then.
        Also if it is right again, but readings were stored in the meantime."""
        return self._clock.correction() or (moment.utc if self._highest_meanwhile else None)

    def _correct_times(self, store: ReadingStore, moment: Moment) -> None:
        """After the clock was set, begin the check of all rooms again. This comes before the next
        reading is stored, because later nobody can tell old and new ones apart.

        But an error here must never stop the storing. Then this tries again a minute later, and
        the highest humidity until then is kept for the open tickets.
        """
        until = self._uncorrected(moment)
        if until is None or moment.monotonic < self._next_correction:
            return
        self._next_correction = moment.monotonic + HUMIDITY_INTERVAL
        try:
            store.correct_times(until, self._highest_meanwhile)
        except Exception as error:
            if store.closed:
                raise  # as in `_check_humidity`
            logger.error("cannot correct times after the clock was set: %s", type(error).__name__)
        else:
            self._clock.confirm()
            self._highest_meanwhile.clear()
            self._next_correction = 0.0

    def _forget_wrong_times(self, store: ReadingStore, moment: Moment) -> None:
        """Mark the readings with a wrong time as soon as the clock can be trusted. Every second
        counts, because the app shows such a reading as the current one when its time comes.

        An error here must never stop the storing of readings. A lock delays them by 0.2 seconds.
        Only the lights are different: nothing else uses their table, so an error there would also
        stop the storing itself.
        """
        now = moment.monotonic
        if not self._wrong_times or not self._is_still_right(moment):
            return
        if not self._wrong_times.lights_are_right:
            if deleted := store.delete_wrong_lights(self._wrong_times.now):
                logger.warning("deleted %d states of lights, their time was wrong", deleted)
            self._wrong_times.lights_are_right = True
        if now < self._next_marking:
            return
        if self._uncorrected(moment):
            return  # it needs the readings before their mark, and tries again
        self._next_marking = now + MARKING_INTERVAL  # if this fails
        try:
            marked = store.forget_wrong_times(self._wrong_times)
        except Exception as error:
            if store.closed:
                raise  # as in `_check_humidity`
            if not self._marking_failed:
                self._marking_failed = True
                logger.error("cannot mark the wrong times, trying again: %s", type(error).__name__)
            return
        if marked:
            logger.warning("ignoring %d readings, their time was wrong", marked)
        self._wrong_times = None
        self._wrong_times_forgotten = True

    def _check_humidity(self, store: ReadingStore, moment: Moment) -> None:
        """Do one step: find the rooms, or check one of them. After the clock was set, no room is
        checked before `_correct_times` worked. As soon as the clock can be trusted, no room is
        checked before the readings with a wrong time are marked.

        An error here must never stop the storing of readings. The next round tries again.
        """
        if self._uncorrected(moment) or self._wrong_times:
            return
        now = moment.monotonic
        what = "the rooms"
        try:
            if self._unchecked:
                room = self._unchecked.popleft()
                what = f"room {room}"
                if store.check_humidity(room):
                    self._unchecked.append(room)  # after an interruption
            elif now >= self._next_humidity:
                self._next_humidity = now + HUMIDITY_INTERVAL
                self._unchecked.extend(store.rooms())
        except Exception as error:
            if store.closed:
                raise  # the database is gone, which is an outage like any other
            # The full text could contain a reading.
            logger.error("cannot check the humidity of %s: %s", what, type(error).__name__)


def _parser(topic: str) -> Callable[[bytes], Message]:
    if topic.startswith(HEATING):
        return parse_heating
    if topic.startswith(LIGHTS):
        return parse_light
    return parse_rejection if topic.endswith(REJECTED) else parse


def _hides_later_ones(content: Message, moment: Moment) -> bool:
    return isinstance(content, Rejection) and content.rejected_at > moment.utc + MAX_FUTURE


def load_retention(environment: Mapping[str, str]) -> timedelta:
    text = environment.get("READINGS_RETENTION_DAYS", "") or str(DEFAULT_RETENTION_DAYS)
    if not text.isdecimal() or not MIN_RETENTION_DAYS <= int(text) <= MAX_RETENTION_DAYS:
        raise SettingsError(
            f"READINGS_RETENTION_DAYS must be a whole number from {MIN_RETENTION_DAYS} "
            f"to {MAX_RETENTION_DAYS}"
        )
    return timedelta(days=int(text))


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    try:
        retention = load_retention(os.environ)
        broker = load_broker_settings(os.environ)
        if broker is None:
            raise SettingsError("HCR_MQTT_HOST is missing")
        options = connection_options(os.environ)
    except SettingsError as error:
        logger.error("%s", error)
        return 2

    @contextmanager
    def open_store() -> Iterator[ReadingStore]:
        with psycopg.connect(**options) as connection:
            yield ReadingStore(connection)

    closed = bool(os.environ.get("HCR_CLOSED"))
    worker = Worker(broker, open_store, retention=retention, closed=closed)
    for number in (signal.SIGTERM, signal.SIGINT):
        signal.signal(number, lambda *_: worker.stop())
    try:
        worker.run()
    except psycopg.Error as error:
        # For example a missing table or right. Trying again would not help, and the broker
        # keeps the messages. The full text could contain a reading.
        logger.error("unexpected database error: %s", type(error).__name__)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())

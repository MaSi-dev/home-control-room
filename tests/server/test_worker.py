import contextlib
import json
import logging
import threading
import time
from datetime import UTC, datetime, timedelta

import psycopg
import pytest
from support.fake_broker import wait_until

from home_control_room.mqtt import SettingsError
from home_control_room.server import humidity_check
from home_control_room.server import worker as worker_module
from home_control_room.server.readings import HeatingReading, LightReading, Reading, Rejection
from home_control_room.server.store import ReadingStore
from home_control_room.server.worker import ClockWatch, Worker, load_retention

NOW = datetime(2030, 1, 1, 12, tzinfo=UTC)

# paho leaves it to Python to close a Unix socket whose connection failed.
pytestmark = pytest.mark.filterwarnings("ignore:unclosed <socket:ResourceWarning")


def message(second, room="bedroom", *, now=NOW):
    time = (now - timedelta(hours=1) + timedelta(seconds=second)).isoformat()
    values = {"temperature": 20.5, "humidity": 50.0, "battery": 100, "rssi": -60}
    return json.dumps({"time": time, "room": room} | values).encode()


class FakeStore:
    """Stands in for ReadingStore. It can be unavailable, or refuse a room."""

    def __init__(self):
        self.available = True
        self.error = None
        self.refused_room = None
        self.saved = []
        self.batches = 0
        self.opened = 0
        self.old = 0
        self.limits = []
        self.behind = 0
        self.room_ids = [1]
        self.checks = []  # of the humidity: which room
        self.forgotten = []  # the times that were said to be right
        self.forget_error = None
        self.corrections = []  # of the clock
        self.correction_error = None
        self.backlog = {}  # how many more checks a room needs
        self.check_error = None
        self.closed = False
        self.steps = []  # what the worker did, in this order

    @contextlib.contextmanager
    def open(self):
        self.opened += 1
        self.check()
        yield self

    def check(self):
        if not self.available:
            raise psycopg.OperationalError("server is down\nmore details")
        if self.error:
            raise self.error

    def save(self, readings):
        self.check()
        if any(message.room == self.refused_room for message in readings):
            raise psycopg.errors.CheckViolation("private reading")
        self.steps.append("save")
        self.batches += 1
        self.saved += readings

    def delete_older_than(self, limit):
        self.limits.append(limit)
        deleted, self.old = min(self.old, 10), max(self.old - 10, 0)
        return deleted

    def rooms_behind(self, limit):
        return self.behind

    def rooms(self):
        self.steps.append("rooms")
        if self.check_error:
            raise self.check_error
        return self.room_ids

    def forget_wrong_times(self, now):
        self.steps.append("forget")
        if self.forget_error:
            raise self.forget_error
        self.forgotten.append(now)
        return 7

    def correct_resets(self, by, *, since, until, now):
        self.steps.append("correct")
        if self.correction_error:
            raise self.correction_error
        self.corrections.append((by, since, until, now))

    def check_humidity(self, room):
        self.steps.append(room)
        self.checks.append(room)
        if self.check_error:
            raise self.check_error
        self.backlog[room] = self.backlog.get(room, 0) - 1
        return self.backlog[room] > 0


@pytest.fixture
def store():
    return FakeStore()


@pytest.fixture
def healthy_file(tmp_path):
    return tmp_path / "healthy"


@pytest.fixture
def start(broker, store, healthy_file, monkeypatch, caplog):
    """Return a function that starts a worker in the background."""
    monkeypatch.setattr(worker_module, "RECEIVE_TIMEOUT", 0.01)
    monkeypatch.setattr(worker_module, "MAX_RETRY_DELAY", 0.02)
    caplog.set_level(logging.INFO)
    errors = []
    running = []

    def start(**options):
        worker = Worker(
            broker.settings,
            store.open,
            **{
                "retention": timedelta(days=31),
                "healthy_file": healthy_file,
                "retry_delay": 0.01,
                "utc_now": lambda: NOW,
            }
            | options,
        )

        def run():
            try:
                worker.run()
            except Exception as error:
                errors.append(error)

        thread = threading.Thread(target=run)
        thread.start()
        running.append((worker, thread))
        return worker, thread, errors

    yield start
    for worker, thread in running:
        worker.stop()
        thread.join(timeout=5)
        assert not thread.is_alive()


def subscribe_once(start, broker):
    """Let a worker run for a moment. From now on the broker keeps messages for it."""
    worker, thread, _ = start()
    wait_until(lambda: broker.subscribed)
    worker.stop()
    thread.join(timeout=5)


def test_readings_are_stored_and_then_confirmed(start, broker, store):
    start()
    wait_until(lambda: broker.subscribed)
    payloads = [message(second) for second in range(250)]
    broker.deliver(*payloads)
    wait_until(lambda: len(broker.confirmed) == 250)
    assert broker.confirmed == payloads
    assert [reading.measured_at.second for reading in store.saved[:3]] == [0, 1, 2]
    assert len(store.saved) == 250


def test_waiting_messages_are_stored_in_batches(start, broker, store):
    subscribe_once(start, broker)
    broker.deliver(*[message(second) for second in range(250)])
    start()
    wait_until(lambda: len(broker.confirmed) == 250)
    assert store.batches < 50


def test_nothing_is_confirmed_while_the_database_is_down(start, broker, store, caplog):
    start()
    wait_until(lambda: broker.subscribed)
    broker.deliver(message(1))
    wait_until(lambda: len(broker.confirmed) == 1)
    store.available = False
    broker.deliver(message(2), message(3))
    wait_until(lambda: store.opened > 5)
    assert len(broker.confirmed) == 1
    store.available = True
    wait_until(lambda: len(broker.confirmed) == 3)
    assert [reading.measured_at.second for reading in store.saved] == [1, 2, 3]
    # Logged once in spite of many attempts.
    assert caplog.messages == [
        "connected, storing readings",
        "no connection to the database, trying again: server is down",
        "connected, storing readings",
    ]


def test_nothing_is_lost_if_the_database_is_missing_at_the_very_first_start(start, broker, store):
    store.available = False
    start()
    wait_until(lambda: broker.subscribed)
    broker.deliver(message(1))
    wait_until(lambda: store.opened > 3)
    assert broker.confirmed == []
    store.available = True
    wait_until(lambda: len(broker.confirmed) == 1)
    assert len(store.saved) == 1


def test_broker_that_does_not_answer_the_subscription(start, broker, store, caplog, monkeypatch):
    monkeypatch.setattr(worker_module, "SUBSCRIBE_TIMEOUT", 0.05)
    monkeypatch.setattr(broker, "_subscribe", lambda connection, body: None)
    start()
    wait_until(lambda: broker.logins > 2)
    assert caplog.messages == [
        "no connection to the MQTT broker, trying again: no answer to the subscription"
    ]
    assert store.opened == 0


def test_missing_broker_at_the_start_and_later(start, broker, store, caplog):
    def outages():
        return sum("no connection to the MQTT broker" in text for text in caplog.messages)

    broker.stop()
    start()
    wait_until(lambda: outages() == 1)
    time.sleep(0.05)  # more attempts
    broker.start()
    wait_until(lambda: broker.subscribed)
    broker.deliver(message(1))
    wait_until(lambda: len(broker.confirmed) == 1)
    broker.stop()
    wait_until(lambda: outages() == 2)
    broker.deliver(message(2))
    broker.start()
    wait_until(lambda: len(broker.confirmed) == 2)
    assert len(store.saved) == 2
    assert outages() == 2


def test_invalid_messages_are_skipped_and_do_not_come_back(start, broker, store, caplog):
    start()
    wait_until(lambda: broker.subscribed)
    broker.deliver(b"private text", message(1), b'{"room": "private"}', message(2))
    wait_until(lambda: len(broker.confirmed) == 4)
    assert len(store.saved) == 2
    assert "skipping an invalid message: not valid JSON" in caplog.messages
    assert "private" not in caplog.text


def test_rejections_are_recognised_by_their_topic(start, broker, store, caplog):
    subscribe_once(start, broker)
    rejection = json.dumps({"time": NOW.isoformat(), "room": "attic", "reason": "jump"}).encode()
    broker.deliver(message(1))
    broker.deliver(rejection, b'{"room": "private"}', topic="hcr/readings/govee/rejected")
    broker.deliver(rejection)  # not a reading
    broker.deliver(message(2))
    start()
    wait_until(lambda: len(broker.confirmed) == 5)
    assert [type(saved) for saved in store.saved] == [Reading, Rejection, Reading]
    assert store.saved[1] == Rejection("attic", NOW)
    assert "skipping an invalid message: temperature is not a number" in caplog.messages
    assert "skipping an invalid message: time is not a date and time" in caplog.messages
    assert "private" not in caplog.text


def test_message_that_the_database_refuses_does_not_block_the_others(start, broker, store, caplog):
    subscribe_once(start, broker)
    store.refused_room = "refused"
    broker.deliver(message(1), message(2, room="refused"), message(3))
    start()
    wait_until(lambda: len(broker.confirmed) == 3)
    assert [reading.room for reading in store.saved] == ["bedroom", "bedroom"]
    assert "the database refused a message: CheckViolation" in caplog.messages
    assert "private" not in caplog.text


def test_other_database_errors_end_the_worker_without_losing_messages(start, broker, store):
    subscribe_once(start, broker)
    store.error = psycopg.errors.InsufficientPrivilege("not allowed")
    broker.deliver(message(1))
    _, thread, errors = start()
    thread.join(timeout=5)
    assert [type(error) for error in errors] == [psycopg.errors.InsufficientPrivilege]
    assert broker.confirmed == []


@pytest.mark.parametrize("problem", ["login", "subscription"])
def test_refusal_of_the_broker_is_reported(start, broker, caplog, healthy_file, problem):
    if problem == "login":
        broker.settings = type(broker.settings)(
            broker.settings.address, True, broker.settings.username, "wrong password"
        )
    else:
        broker.refuse_subscription = True
    start()
    wait_until(lambda: broker.logins > 3)
    text = {"login": "Not authorized", "subscription": "the subscription was refused"}[problem]
    assert caplog.messages == [f"no connection to the MQTT broker, trying again: {text}"]
    assert not healthy_file.exists()


def test_health_file_shows_whether_both_connections_work(
    start, broker, store, healthy_file, monkeypatch
):
    monkeypatch.setattr(worker_module, "CHECK_INTERVAL", 0.01)
    worker, thread, _ = start()
    wait_until(healthy_file.exists)
    store.available = False  # noticed without any message
    wait_until(lambda: not healthy_file.exists())
    store.available = True
    wait_until(healthy_file.exists)
    broker.stop()
    wait_until(lambda: not healthy_file.exists())
    broker.start()
    wait_until(healthy_file.exists)
    worker.stop()
    thread.join(timeout=5)
    assert not healthy_file.exists()


class Clocks:
    """Both clocks of a computer. The test decides how fast the time passes.

    The worker first asks for the time and then for the seconds. Both answers are from the same
    moment, although the test runs at the same time in another thread.
    """

    def __init__(self):
        self.utc = NOW
        self.seconds = 1000.0
        self._lock = threading.Lock()
        self._seen = 0.0
        self._jump = None

    def pass_time(self, seconds, *, then_jump=None):
        """With `then_jump`, the clock is set directly after the worker has seen this time."""
        with self._lock:
            self.seconds += seconds
            self.utc += timedelta(seconds=seconds)
            self._jump = then_jump

    def _utc_now(self):
        with self._lock:
            self._seen = self.seconds
            return self.utc

    def _monotonic(self):
        with self._lock:
            if self._jump is not None and self._seen == self.seconds:
                self.utc, self._jump = self.utc + self._jump, None
            return self._seen

    def options(self):
        return {"utc_now": self._utc_now, "monotonic": self._monotonic}


def after_some_messages(broker):
    """Wait until the worker has surely looked at the clocks again."""
    for _ in range(3):
        count = len(broker.confirmed)
        broker.deliver(message(count))
        wait_until(lambda count=count: len(broker.confirmed) > count)


def test_old_readings_are_deleted_completely_and_then_once_a_day(start, broker, store):
    clocks = Clocks()
    store.old = 25
    start(**clocks.options())
    wait_until(lambda: broker.subscribed)
    after_some_messages(broker)
    clocks.pass_time(3590)
    after_some_messages(broker)
    assert store.limits == []  # the clock must be right for an hour first
    clocks.pass_time(20)
    wait_until(lambda: len(store.limits) == 4)  # 10, 10, 5 and nothing left
    assert store.limits == [clocks.utc - timedelta(days=31)] * 4

    broker.drop_connections()  # does not start an extra cleanup
    clocks.pass_time(23 * 3600)
    after_some_messages(broker)
    assert len(store.limits) == 4
    clocks.pass_time(3600)
    wait_until(lambda: len(store.limits) == 5)


def test_nothing_is_deleted_after_the_clock_was_set(start, broker, store, caplog):
    clocks = Clocks()
    start(**clocks.options())
    wait_until(lambda: broker.subscribed)
    after_some_messages(broker)
    # The daily cleanup is due in the same moment in which the clock is wrong.
    clocks.seconds += 4000
    clocks.utc += timedelta(days=400)
    after_some_messages(broker)
    clocks.pass_time(3000)
    after_some_messages(broker)
    clocks.utc -= timedelta(days=400)  # right again
    after_some_messages(broker)
    clocks.pass_time(3000)
    after_some_messages(broker)
    assert store.limits == []
    assert sum("the clock was set" in text for text in caplog.messages) == 2
    clocks.pass_time(700)
    wait_until(lambda: len(store.limits) == 1)
    assert store.limits == [clocks.utc - timedelta(days=31)]


@pytest.mark.parametrize("wrong", [timedelta(days=-3), timedelta(days=3650)])
def test_waiting_readings_survive_a_wrong_clock_after_a_start(start, broker, store, caplog, wrong):
    """Without network, a Pi starts with an old time. Nobody knows this yet."""
    rejection = json.dumps({"time": NOW.isoformat(), "room": "attic", "reason": "jump"}).encode()
    subscribe_once(start, broker)
    broker.deliver(message(1), b"{}", message(2))
    broker.deliver(rejection, topic="hcr/readings/govee/rejected")
    clocks = Clocks()
    clocks.utc += wrong
    start(**clocks.options())
    wait_until(lambda: len(broker.confirmed) == 4)
    begin = NOW - timedelta(hours=1)
    assert [one.measured_at - begin for one in store.saved[:2]] == [
        timedelta(seconds=1),
        timedelta(seconds=2),
    ]
    # A warning from the future would hide all later ones. The collector sends it again.
    is_ahead = wrong < timedelta(0)
    assert store.saved[2:] == ([] if is_ahead else [Rejection("attic", NOW)])
    assert caplog.messages.count("skipping a message: its time is in the future") == is_ahead
    assert not any("time" in text for text in caplog.messages if "invalid" in text)
    assert store.limits == []


def test_a_wrong_time_is_only_refused_while_the_clock_is_trusted(start, broker, store, caplog):
    clocks = Clocks()
    start(**clocks.options())
    wait_until(lambda: broker.subscribed)
    after_some_messages(broker)

    def saved(second, *, now):
        """Whether the worker stores a reading from about this time."""
        before = len(store.saved)
        count = len(broker.confirmed)
        broker.deliver(message(second, now=now))
        wait_until(lambda: len(broker.confirmed) > count)
        return len(store.saved) > before

    clocks.pass_time(3500)
    assert saved(100, now=clocks.utc + timedelta(hours=2))
    assert saved(100, now=clocks.utc - timedelta(days=40))
    clocks.pass_time(200)
    assert not saved(101, now=clocks.utc + timedelta(hours=2))
    assert not saved(101, now=clocks.utc - timedelta(days=40))
    assert saved(101, now=clocks.utc)
    hour = timedelta(hours=1)
    assert saved(300, now=clocks.utc + hour)  # exactly 5 minutes ahead is normal
    assert not saved(301, now=clocks.utc + hour)
    texts = [text for text in caplog.messages if "skipping" in text]
    assert texts == [
        "skipping a message: its time is in the future",
        "skipping a message: its time is too long ago",
        "skipping a message: its time is in the future",
    ]
    # Somebody sets the clock back, and the next message comes before the worker looks at it.
    now = clocks.utc
    clocks.utc -= timedelta(days=3)
    assert saved(102, now=now)


@pytest.mark.parametrize("steady", [False, True])
def test_a_rejection_from_the_future_is_never_stored(start, broker, store, steady):
    clocks = Clocks()
    start(**clocks.options())
    wait_until(lambda: broker.subscribed)
    after_some_messages(broker)
    if steady:
        clocks.pass_time(3700)
        after_some_messages(broker)
    count, saved = len(broker.confirmed), len(store.saved)
    times = [clocks.utc + timedelta(minutes=5, seconds=second) for second in (0, 1)]
    for time_ in times:
        document = {"time": time_.isoformat(), "room": "attic", "reason": "jump"}
        broker.deliver(json.dumps(document).encode(), topic="hcr/readings/govee/rejected")
    wait_until(lambda: len(broker.confirmed) == count + 2)
    assert store.saved[saved:] == [Rejection("attic", times[0])]


@pytest.mark.parametrize(
    ("jump", "sent"),
    [
        # The clock is right, and then somebody sets it back.
        (timedelta(days=-3), timedelta(0)),
        (timedelta(days=400), timedelta(0)),
        # It was wrong for more than an hour, and is right again after the worker looked at it.
        (timedelta(days=3), timedelta(days=3)),
        (timedelta(days=-400), timedelta(days=-400)),
    ],
)
def test_no_message_is_lost_if_the_clock_jumps_during_the_decision(
    start, broker, store, monkeypatch, jump, sent
):
    clocks = Clocks()
    receive = Worker._receive
    armed = threading.Event()

    def receive_then_jump(self, client, messages):
        receive(self, client, messages)
        if messages and armed.is_set():
            armed.clear()
            clocks.pass_time(0, then_jump=jump)

    monkeypatch.setattr(Worker, "_receive", receive_then_jump)
    start(**clocks.options())
    wait_until(lambda: broker.subscribed)
    after_some_messages(broker)
    clocks.pass_time(3700)
    after_some_messages(broker)
    saved, count = len(store.saved), len(broker.confirmed)
    time_ = clocks.utc + sent
    armed.set()
    broker.deliver(message(0, now=time_ + timedelta(hours=1)))
    wait_until(lambda: len(broker.confirmed) > count)
    assert [one.measured_at for one in store.saved[saved:]] == [time_]


@pytest.mark.parametrize("jump", [timedelta(days=400), timedelta(days=-400)])
def test_nothing_is_deleted_or_marked_if_the_clock_jumps_during_the_decision(
    start, broker, store, jump
):
    clocks = Clocks()
    start(**clocks.options())
    wait_until(lambda: broker.subscribed)
    after_some_messages(broker)
    clocks.pass_time(3500)
    after_some_messages(broker)
    clocks.pass_time(200, then_jump=jump)  # now both would be due
    after_some_messages(broker)
    assert (store.limits, store.forgotten) == ([], [])
    clocks.pass_time(3700)
    wait_until(lambda: store.forgotten and store.limits)
    assert store.forgotten == [clocks.utc]
    assert store.limits == [clocks.utc - timedelta(days=31)]


def test_no_room_is_checked_before_the_wrong_times_are_forgotten(start, broker, store, caplog):
    clocks = Clocks()
    store.room_ids = [1, 2]
    store.forget_error = psycopg.errors.LockNotAvailable("private")
    start(**clocks.options())
    wait_until(lambda: broker.subscribed)
    wait_until(lambda: store.checks == [1, 2])
    after_some_messages(broker)
    assert "forget" not in store.steps  # nobody knows yet which time is right
    store.steps.clear()
    clocks.pass_time(3700)
    wait_until(lambda: "forget" in store.steps)
    after_some_messages(broker)
    assert [step for step in store.steps if step != "save"] == ["forget"]  # and not each second
    assert "cannot check the humidity of the rooms: LockNotAvailable" in caplog.messages
    store.forget_error = None
    clocks.pass_time(60)
    wait_until(lambda: len(store.checks) == 4)
    clocks.pass_time(60)
    wait_until(lambda: len(store.checks) == 6)
    once = ["forget", "forget", "rooms", 1, 2, "rooms", 1, 2]
    assert [step for step in store.steps if step != "save"] == once
    assert caplog.messages.count("ignoring 7 readings, their time was wrong") == 1
    clocks.utc += timedelta(days=1)  # and once more after each change of the clock
    after_some_messages(broker)
    clocks.pass_time(3700)
    wait_until(lambda: len(store.forgotten) == 2)


def test_no_room_is_checked_before_the_pauses_are_corrected(start, broker, store, caplog):
    clocks = Clocks()
    start(**clocks.options())
    wait_until(lambda: store.checks == [1])
    after_some_messages(broker)
    assert "correct" not in store.steps
    store.steps.clear()
    store.correction_error = psycopg.errors.LockNotAvailable("private")
    clocks.pass_time(500)
    wait_until(lambda: len(store.checks) == 2)
    old_now, started = clocks.utc, clocks.utc - timedelta(seconds=clocks.seconds)
    store.steps.clear()
    clocks.utc += timedelta(hours=13)
    wait_until(lambda: "correct" in store.steps)
    after_some_messages(broker)
    text = "cannot check the humidity of the rooms after the clock was set: LockNotAvailable"
    assert caplog.messages.count(text) == 1  # and not each second
    clocks.pass_time(60)
    wait_until(lambda: store.steps.count("correct") == 2)
    after_some_messages(broker)
    assert [step for step in store.steps if step != "save"] == ["correct", "correct"]
    store.correction_error = None
    clocks.pass_time(60)
    wait_until(lambda: len(store.checks) == 3)
    clocks.pass_time(60)
    wait_until(lambda: len(store.checks) == 4)
    once = ["correct", "correct", "correct", "rooms", 1, "rooms", 1]
    assert [step for step in store.steps if step != "save"] == once
    now = old_now + timedelta(hours=13, seconds=120)
    assert store.corrections == [(timedelta(hours=13), started, old_now, now)]


def test_a_clock_that_was_set_twice_is_corrected_once(start, broker, store):
    """The database did not answer in between."""
    clocks = Clocks()
    start(**clocks.options())
    wait_until(lambda: store.checks == [1])
    store.correction_error = psycopg.errors.LockNotAvailable("private")
    clocks.utc += timedelta(hours=13)
    after_some_messages(broker)
    clocks.utc -= timedelta(hours=13)
    after_some_messages(broker)
    store.correction_error = None
    clocks.pass_time(60)
    wait_until(lambda: len(store.checks) == 2)
    assert store.corrections == []


def test_each_room_is_checked_once_a_minute(start, broker, store):
    clocks = Clocks()
    store.room_ids = [1, 2, 3]
    store.backlog = {2: 3}  # after an interruption, it goes on at once until it is done
    start(**clocks.options())
    wait_until(lambda: broker.subscribed)
    wait_until(lambda: len(store.checks) == 5)
    after_some_messages(broker)
    assert store.checks == [1, 2, 3, 2, 2]
    for count in (8, 11):
        clocks.pass_time(59)
        after_some_messages(broker)
        assert len(store.checks) == count - 3
        clocks.pass_time(1)
        wait_until(lambda count=count: len(store.checks) == count)
    assert store.checks[-3:] == [1, 2, 3]


def test_messages_come_between_two_rooms(start, broker, store):
    """So they never wait for more than one room."""
    store.room_ids = [1, 2, 3]
    check = store.check_humidity

    def check_humidity(room):
        broker.deliver(message(room))  # arrives while the room is being checked
        return check(room)

    store.check_humidity = check_humidity
    start(monotonic=lambda: 5000.0)
    wait_until(lambda: len(broker.confirmed) == 3)
    assert store.steps == ["rooms", 1, "save", 2, "save", 3, "save"]


@pytest.mark.parametrize("error", [ValueError, psycopg.errors.LockNotAvailable])
def test_an_error_in_the_check_does_not_stop_the_readings(start, broker, store, caplog, error):
    """The second one is also an `OperationalError`, but the connection still works."""
    clocks = Clocks()
    store.check_error = error("private reading")
    start(**clocks.options())
    wait_until(lambda: broker.subscribed)
    after_some_messages(broker)
    assert store.steps.count("rooms") == 1  # and not again and again
    clocks.pass_time(60)
    wait_until(lambda: store.steps.count("rooms") == 2)
    after_some_messages(broker)
    assert (len(store.saved), store.opened) == (6, 1)
    text = f"cannot check the humidity of the rooms: {error.__name__}"
    assert caplog.messages.count(text) == 2
    assert "private" not in caplog.text


def test_a_room_that_cannot_be_checked_does_not_stop_the_others(start, broker, store, caplog):
    store.room_ids = [1, 2, 3]
    check = store.check_humidity

    def check_humidity(room):
        check(room)
        if room == 2:
            raise psycopg.errors.InsufficientPrivilege("private")

    store.check_humidity = check_humidity
    start(monotonic=lambda: 5000.0)
    wait_until(lambda: store.checks == [1, 2, 3])
    assert "cannot check the humidity of room 2: InsufficientPrivilege" in caplog.messages
    assert "private" not in caplog.text


def test_a_lost_database_during_the_check_is_an_outage(start, broker, store, caplog):
    store.check_error = psycopg.OperationalError("server is down")
    store.closed = True
    start()
    wait_until(lambda: broker.subscribed)
    wait_until(lambda: "no connection to the database, trying again: server is down"
        in caplog.messages)  # fmt: skip
    store.check_error = None
    store.closed = False
    broker.deliver(message(1))
    wait_until(lambda: len(broker.confirmed) == 1)
    assert store.opened > 1


def test_somebody_hears_about_readings_that_cannot_be_deleted(start, broker, store, caplog):
    clocks = Clocks()
    store.behind = 2
    start(**clocks.options())
    wait_until(lambda: broker.subscribed)
    after_some_messages(broker)
    text = "2 rooms keep their old readings, because their humidity was not checked"
    for count in (1, 2):  # once a day
        clocks.pass_time(24 * 3600)
        wait_until(lambda count=count: caplog.messages.count(text) == count)
        after_some_messages(broker)
        assert caplog.messages.count(text) == count


def heating_message(second, room="bedroom", *, now=NOW, **changes):
    time = (now - timedelta(hours=1) + timedelta(seconds=second)).isoformat()
    values = {"temperature": 19.5, "target_temperature": 21.0, "valve_position": 35}
    return json.dumps({"time": time, "room": room} | values | changes).encode()


HEATING = "hcr/heating/bosch"


def light_message(second, *, now=NOW, **changes):
    time = (now - timedelta(hours=1) + timedelta(seconds=second)).isoformat()
    values = {"room": "bedroom", "light": "Ceiling", "on": True, "brightness": 60}
    return json.dumps({"time": time} | values | {"reachable": True} | changes).encode()


LIGHTS = "hcr/lights/ikea"


def test_the_worker_gets_readings_heating_and_lights(start, broker, store):
    start()
    wait_until(lambda: broker.subscribed)
    assert broker.topics == ["hcr/readings/#", "hcr/heating/#", "hcr/lights/#"]
    broker.deliver(heating_message(0), topic=HEATING)
    broker.deliver(light_message(0), topic=LIGHTS)
    broker.deliver(message(0))
    wait_until(lambda: len(broker.confirmed) == 3)
    assert [type(saved) for saved in store.saved] == [HeatingReading, LightReading, Reading]


def test_the_topic_decides_what_a_message_is(start, broker, store, caplog):
    start()
    wait_until(lambda: broker.subscribed)
    broker.deliver(message(0), topic=HEATING)
    broker.deliver(heating_message(0))
    broker.deliver(heating_message(0, valve_position="secret"), topic=HEATING)
    broker.deliver(light_message(0), topic=HEATING)
    broker.deliver(heating_message(0), topic=LIGHTS)
    broker.deliver(light_message(0, light="secret\n"), topic=LIGHTS)
    wait_until(lambda: len(broker.confirmed) == 6)
    assert store.saved == []
    assert sum("skipping an invalid message" in text for text in caplog.messages) == 6
    assert "secret" not in caplog.text


def test_heating_waits_in_the_broker_while_the_database_is_down(start, broker, store):
    store.available = False
    start()
    wait_until(lambda: broker.subscribed)
    broker.deliver(heating_message(0), topic=HEATING)
    time.sleep(0.1)
    assert broker.confirmed == []
    store.available = True
    wait_until(lambda: len(broker.confirmed) == 1)
    assert len(store.saved) == 1


# --- With the real database ---


def test_heating_opens_no_ticket(start_real, broker, owner, monkeypatch):
    """Also in a room without a humidity sensor."""
    monkeypatch.setattr(worker_module, "HUMIDITY_INTERVAL", 0.01)
    now = datetime.now(UTC)
    start_real(utc_now=lambda: now)
    wait_until(lambda: broker.subscribed)
    broker.deliver(*[heating_message(60 * n, now=now) for n in range(50)], topic=HEATING)
    rows = "SELECT count(*) FROM heating_readings"
    wait_until(lambda: owner.execute(rows).fetchone() == (50,))
    time.sleep(0.1)
    assert owner.execute("SELECT count(*) FROM tickets").fetchone() == (0,)
    assert owner.execute("SELECT count(*) FROM readings").fetchone() == (0,)


def test_the_log_says_nothing_about_lights(start_real, broker, owner, caplog):
    """It would show habits."""
    now = datetime.now(UTC)
    caplog.set_level("DEBUG")
    start_real(utc_now=lambda: now)
    wait_until(lambda: broker.subscribed)
    states = [light_message(60 * n, now=now, on=n % 2 == 0, brightness=None) for n in range(6)]
    broker.deliver(*states, light_message(400, now=now, light="x" * 101), topic=LIGHTS)
    wait_until(lambda: len(broker.confirmed) == 7)
    assert owner.execute("SELECT count(*) FROM light_states").fetchone() == (6,)
    assert "Ceiling" not in caplog.text
    assert "bedroom" not in caplog.text


@pytest.fixture
def start_real(store, worker_db, start):
    """Start a worker with the real `ReadingStore`.

    `start` comes last, so that pytest stops the worker before it closes the connection.
    """

    @contextlib.contextmanager
    def open_store():
        yield ReadingStore(worker_db)

    def start_real(**options):
        store.open = open_store
        return start(**options)

    return start_real


def test_readings_are_stored_while_rooms_are_locked(start_real, broker, owner, caplog):
    rooms = ["attic", "bathroom", "bedroom", "cellar"]
    for room in rooms:
        owner.execute("INSERT INTO rooms (name) VALUES (%s)", [room])
    longest = 0.0
    with owner.transaction():
        owner.execute("SELECT FROM rooms FOR NO KEY UPDATE")
        start_real()
        wait_until(lambda: broker.subscribed)
        for second in range(40):
            begin = time.monotonic()
            broker.deliver(message(second, room=rooms[second % 4]))
            wait_until(lambda second=second: len(broker.confirmed) == second + 1)
            longest = max(longest, time.monotonic() - begin)
        assert owner.execute("SELECT count(*) FROM readings").fetchone() == (40,)
        wait_until(lambda: sum("cannot check" in text for text in caplog.messages) == 4)
    assert longest < 0.6
    errors = [text for text in caplog.messages if "cannot check" in text]
    assert errors == [f"cannot check the humidity of room {n}: LockNotAvailable"
        for n in (1, 2, 3, 4)]  # fmt: skip


def test_the_worker_opens_a_ticket(start_real, broker, owner, monkeypatch):
    monkeypatch.setattr(worker_module, "HUMIDITY_INTERVAL", 0.01)
    now = datetime.now(UTC)
    owner.execute(
        "INSERT INTO rooms (name, humidity_checked_until) VALUES ('bathroom', %s)",
        [now - timedelta(days=1)],
    )
    start_real(utc_now=lambda: now)
    wait_until(lambda: broker.subscribed)
    broker.deliver(*[
        json.dumps({"time": (now - timedelta(minutes=minute)).isoformat(), "room": "bathroom",
            "temperature": 20.5, "humidity": 70.0, "battery": 100, "rssi": -60}).encode()
        for minute in range(40, 0, -1)
    ])  # fmt: skip
    wait_until(lambda: owner.execute("SELECT count(*) FROM tickets").fetchone() == (1,))


def test_a_backlog_from_the_future_opens_its_ticket_when_the_clock_is_right_again(
    start_real, broker, owner, monkeypatch
):
    """An outage with waiting readings, then a start with a clock that is two days behind."""
    monkeypatch.setattr(worker_module, "HUMIDITY_INTERVAL", 0.01)
    now = datetime.now(UTC)
    owner.execute(
        "INSERT INTO rooms (name, humidity_checked_until) VALUES ('bedroom', %s)",
        [now - timedelta(days=4)],
    )
    behind = "SELECT clock_timestamp() - interval '2 days'"
    with monkeypatch.context() as clock:
        clock.setattr(humidity_check, "_NOW", behind)
        start_real(utc_now=lambda: datetime.now(UTC) - timedelta(days=2))
        wait_until(lambda: broker.subscribed)
        for minute in range(50, 5, -1):
            document = json.loads(message(0)) | {"humidity": 70.0}
            document["time"] = (now - timedelta(minutes=minute)).isoformat()
            broker.deliver(json.dumps(document).encode())
        wait_until(lambda: len(broker.confirmed) == 45)
        assert owner.execute("SELECT count(*) FROM tickets").fetchone() == (0,)
    wait_until(lambda: owner.execute("SELECT count(*) FROM tickets").fetchone() == (1,))


def test_a_person_closes_a_ticket_before_the_clock_is_set_forward(
    start_real, broker, owner, monkeypatch
):
    """The database and the worker have the same clock. The humidity stays high."""
    monkeypatch.setattr(worker_module, "HUMIDITY_INTERVAL", 0.01)
    now = datetime.now(UTC)
    behind = timedelta(hours=13)
    owner.execute(
        "INSERT INTO rooms (name, humidity_checked_until, humidity_reset_at) "
        "VALUES ('bedroom', %s, %s)",
        [now - timedelta(days=4), now - behind - timedelta(minutes=5)],
    )
    owner.execute(
        "INSERT INTO readings SELECT 1, %s - n * interval '1 minute', 20, 70, 87, -66 "
        "FROM generate_series(1, 50) AS n",
        [now],
    )
    reset = "SELECT humidity_reset_at FROM rooms"
    checked = "SELECT humidity_checked_until > %s FROM rooms"
    offset = [behind]
    with monkeypatch.context() as clock:
        clock.setattr(humidity_check, "_NOW", "SELECT clock_timestamp() - interval '13 hours'")
        start_real(
            utc_now=lambda: datetime.now(UTC) - offset[0],
            # Only what happened since the start of the computer is corrected. In CI it has often
            # started only a few minutes ago.
            monotonic=lambda: time.monotonic() + 3600,
        )
        wait_until(lambda: broker.subscribed)
        after_some_messages(broker)
        offset[0] = timedelta()
        wait_until(lambda: owner.execute(reset).fetchone()[0] > now - timedelta(minutes=6))
    wait_until(lambda: owner.execute(checked, [now - timedelta(minutes=2)]).fetchone()[0])
    (moved,) = owner.execute(reset).fetchone()
    assert abs(moved - (now - timedelta(minutes=5))) < timedelta(seconds=1)
    assert owner.execute("SELECT count(*) FROM tickets").fetchone() == (0,)


def test_small_corrections_of_the_clock_are_normal():
    clock = ClockWatch()
    assert not clock.is_steady(NOW, 0)
    assert clock.is_steady(NOW + timedelta(seconds=3600 + 50), 3600)
    assert clock.is_steady(NOW + timedelta(seconds=7200 - 50), 7200)
    assert not clock.is_steady(NOW + timedelta(seconds=7300 - 70), 7300)


def test_retention_setting():
    assert load_retention({}) == timedelta(days=365)
    assert load_retention({"READINGS_RETENTION_DAYS": ""}) == timedelta(days=365)
    assert load_retention({"READINGS_RETENTION_DAYS": "31"}) == timedelta(days=31)


@pytest.mark.parametrize("value", ["30", "0", "-40", "90.5", "one year", "999999999"])
def test_wrong_retention_is_an_error(value):
    with pytest.raises(SettingsError, match="whole number from 31"):
        load_retention({"READINGS_RETENTION_DAYS": value})

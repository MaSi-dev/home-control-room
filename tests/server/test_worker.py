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
from home_control_room.server import humidity_check, rooms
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
        self.saved_with = []  # the time, and the wrong times that are not marked yet
        self.batches = 0
        self.opened = 0
        self.old = 0
        self.limits = []
        self.behind = 0
        self.room_ids = [1]
        self.checks = []  # of the humidity: which room
        self.forgotten = []  # the times that were said to be right
        self.forget_error = None
        self.lights_deleted = []  # the times that were said to be right
        self.lights_error = None
        self.corrections = []  # of the clock
        self.meanwhile = []  # the highest humidity of the rooms for each correction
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

    def save(self, readings, *, now, wrong_times):
        self.check()
        if any(message.room == self.refused_room for message in readings):
            raise psycopg.errors.CheckViolation("private reading")
        self.steps.append("save")
        self.batches += 1
        self.saved_with.append((now, wrong_times))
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

    def forget_wrong_times(self, wrong_times):
        self.steps.append("forget")
        if self.forget_error:
            raise self.forget_error
        self.forgotten.append(wrong_times.now)
        return 7

    def delete_wrong_lights(self, now):
        self.check()
        self.steps.append("lights")
        if self.lights_error:
            raise self.lights_error
        self.lights_deleted.append(now)
        return 3

    def correct_times(self, until, meanwhile):
        self.steps.append("correct")
        if self.correction_error:
            raise self.correction_error
        self.corrections.append(until)
        self.meanwhile.append(dict(meanwhile))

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


def test_a_closed_worker_leaves_all_readings_in_the_broker(
    start, broker, store, healthy_file, caplog
):
    """deploy/server.sh can still throw the database away, for example after a failed restore."""
    worker, thread, errors = start(closed=True)
    wait_until(healthy_file.exists)
    broker.deliver(*[message(second) for second in range(150)])
    time.sleep(0.2)
    assert (broker.confirmed, store.saved, store.steps, store.limits) == ([], [], [], [])
    assert caplog.messages == ["connected, but closed: all readings stay in the broker"]
    worker.stop()
    thread.join(timeout=5)
    assert errors == []
    start()
    wait_until(lambda: len(broker.confirmed) == 150)
    assert len(store.saved) == 150


def test_a_closed_worker_notices_an_outage(start, broker, store, healthy_file, monkeypatch):
    monkeypatch.setattr(worker_module, "CHECK_INTERVAL", 0.01)
    start(closed=True)
    wait_until(healthy_file.exists)
    store.available = False
    wait_until(lambda: not healthy_file.exists())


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


@pytest.mark.parametrize("refused", [None, "refused"])
def test_the_store_hears_about_wrong_times_until_they_are_marked(start, broker, store, refused):
    """Also if it gets the messages one by one, because the database refused one of them."""
    clocks = Clocks()
    store.refused_room = refused
    store.forget_error = psycopg.errors.LockNotAvailable()
    start(**clocks.options())
    wait_until(lambda: broker.subscribed)

    def saved_with():
        store.saved_with.clear()
        count = len(broker.confirmed) + 2
        broker.deliver(message(1), message(2, room="refused"))
        wait_until(lambda: len(broker.confirmed) == count)
        (now, wrong_times), *_ = store.saved_with
        assert now == clocks.utc
        return wrong_times

    assert saved_with() is None
    clocks.pass_time(3700)
    assert saved_with().now == NOW + timedelta(seconds=3600)
    store.forget_error = None
    clocks.pass_time(1)
    assert saved_with() is None  # it is marked before the messages of the same round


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
    assert store.forgotten == [clocks.utc - timedelta(seconds=100)]  # after exactly one hour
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
    # Not in each round.
    assert [step for step in store.steps if step != "save"] == ["lights", "forget"]
    for count in (2, 3):
        clocks.pass_time(1)
        wait_until(lambda count=count: store.steps.count("forget") == count)
        after_some_messages(broker)
    problem = "cannot mark the wrong times, trying again: LockNotAvailable"
    assert caplog.messages.count(problem) == 1  # and not each second
    store.forget_error = None
    clocks.pass_time(1)
    wait_until(lambda: len(store.checks) == 4)
    clocks.pass_time(60)
    wait_until(lambda: len(store.checks) == 6)
    once = ["lights"] + ["forget"] * 4 + ["rooms", 1, 2, "rooms", 1, 2]
    assert [step for step in store.steps if step != "save"] == once
    assert caplog.messages.count("ignoring 7 readings, their time was wrong") == 1
    clocks.utc += timedelta(days=1)  # and once more after each change of the clock
    after_some_messages(broker)
    store.forget_error = psycopg.errors.LockNotAvailable("private")
    clocks.pass_time(3700)
    wait_until(lambda: caplog.messages.count(problem) == 2)
    store.forget_error = None
    clocks.pass_time(1)
    wait_until(lambda: len(store.forgotten) == 2)
    assert "private" not in caplog.text


def test_wrong_times_are_forgotten_before_anything_is_stored(start, broker, store):
    clocks = Clocks()
    start(**clocks.options())
    wait_until(lambda: broker.subscribed)
    after_some_messages(broker)
    clocks.pass_time(3599)  # the last check of the rooms, so the next one is due a minute later
    after_some_messages(broker)
    store.steps.clear()
    clocks.pass_time(1)
    wait_until(lambda: "forget" in store.steps)
    after_some_messages(broker)
    assert store.steps[:2] == ["lights", "forget"]
    assert store.forgotten == store.lights_deleted == [NOW + timedelta(seconds=3600)]


def test_no_room_is_checked_before_it_begins_again(start, broker, store, caplog):
    clocks = Clocks()
    start(**clocks.options())
    wait_until(lambda: store.checks == [1])
    after_some_messages(broker)
    assert "correct" not in store.steps
    store.steps.clear()
    store.correction_error = psycopg.errors.LockNotAvailable("private")
    clocks.pass_time(500)
    wait_until(lambda: len(store.checks) == 2)
    old_now = clocks.utc
    store.steps.clear()
    clocks.utc += timedelta(hours=13)
    wait_until(lambda: "correct" in store.steps)
    after_some_messages(broker)
    text = "cannot correct times after the clock was set: LockNotAvailable"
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
    assert store.corrections == [old_now]


def test_times_are_corrected_before_a_reading_with_a_new_time_is_stored(start, broker, store):
    """The clock was set and readings waited while the database was down."""
    clocks = Clocks()
    start(**clocks.options())
    wait_until(lambda: store.checks == [1])
    store.available = False
    clocks.pass_time(60)
    opened = store.opened
    wait_until(lambda: store.opened > opened + 1)
    store.steps.clear()
    clocks.utc -= timedelta(hours=2)
    broker.deliver(message(0))
    store.available = True
    wait_until(lambda: "save" in store.steps)
    assert store.steps[:2] == ["correct", "save"]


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


def send(broker, clocks, humidity, *, room="bedroom", ago=0):
    time = (clocks.utc - timedelta(seconds=ago)).isoformat()
    values = {"temperature": 20.5, "humidity": humidity, "battery": 100, "rssi": -60}
    count = len(broker.confirmed)
    broker.deliver(json.dumps({"time": time, "room": room} | values).encode())
    wait_until(lambda: len(broker.confirmed) > count)


@pytest.mark.parametrize("by", [timedelta(hours=13), timedelta(hours=-13)])
def test_the_highest_humidity_until_the_correction_works_is_kept(start, broker, store, by):
    clocks = Clocks()
    start(**clocks.options())
    wait_until(lambda: store.checks == [1])
    send(broker, clocks, 99.0)  # the database has this one
    old_now = clocks.utc
    store.correction_error = psycopg.errors.LockNotAvailable("private")
    clocks.utc += by
    wait_until(lambda: "correct" in store.steps)
    for humidity in (70.0, 93.0, 71.0):
        send(broker, clocks, humidity)
    send(broker, clocks, 80.0, room="kitchen")
    send(broker, clocks, 98.0, ago=3600)  # waited somewhere, with another time
    store.correction_error = None
    clocks.pass_time(60)
    wait_until(lambda: store.corrections == [old_now])
    assert store.meanwhile == [{"bedroom": 93.0, "kitchen": 80.0}]
    clocks.utc += by  # the next time begins without them
    wait_until(lambda: len(store.corrections) == 2)
    assert store.meanwhile[1] == {}


def test_the_clock_was_right_again_before_the_correction_worked(start, broker, store):
    """But a reading was stored with a wrong time, so the rooms begin again."""
    clocks = Clocks()
    start(**clocks.options())
    wait_until(lambda: store.checks == [1])
    store.correction_error = psycopg.errors.LockNotAvailable("private")
    clocks.utc += timedelta(hours=13)
    send(broker, clocks, 93.0)
    clocks.utc -= timedelta(hours=13)
    after_some_messages(broker)
    clocks.pass_time(60)
    wait_until(lambda: store.steps.count("correct") == 2)
    assert store.checks == [1]
    store.correction_error = None
    clocks.pass_time(60)
    wait_until(lambda: len(store.checks) == 2)
    assert store.meanwhile == [{"bedroom": 93.0}]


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
def start_real(worker_db, start, store):
    """Start a worker with the real `ReadingStore`."""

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


class BreakableStore(ReadingStore):
    """The real one. The test decides when the database is down."""

    down = False

    def _work(name):
        def work(self, *arguments, **options):
            if self.down:
                raise psycopg.OperationalError("server is down")
            return getattr(ReadingStore, name)(self, *arguments, **options)

        return work

    save, forget_wrong_times, check = _work("save"), _work("forget_wrong_times"), _work("check")
    delete_wrong_lights = _work("delete_wrong_lights")

    @property
    def closed(self):
        return self.down


@pytest.fixture
def home(worker_db, owner, start, store, broker, monkeypatch):
    """A worker, a database and two clocks. All of them agree about the time."""

    class Home:
        clocks = Clocks()
        database = BreakableStore(worker_db)
        _workers = ()

        def start(self):
            for part in self._workers:
                part()
            worker, thread, _ = start(**self.clocks.options())
            self._workers = (worker.stop, thread.join)
            broker.subscribed = False
            wait_until(lambda: broker.subscribed)

        def pass_time(self, seconds):
            time_ = (self.clocks.utc + timedelta(seconds=seconds)).isoformat()
            monkeypatch.setattr(humidity_check, "_NOW", f"SELECT '{time_}'::timestamptz")
            self.clocks.pass_time(seconds)

        def message(self, second, humidity):
            """A reading of a time in this test."""
            time_ = (NOW + timedelta(seconds=second)).isoformat()
            values = {"temperature": 20.5, "humidity": humidity, "battery": 100, "rssi": -60}
            return json.dumps({"time": time_, "room": "bedroom"} | values).encode()

        def heating(self, second, target):
            """The room has a thermostat whose valve is not known."""
            return heating_message(second + 3600, target_temperature=target, valve_position=None)

        def light(self, second, on, **changes):
            return light_message(second + 3600, on=on, brightness=None, **changes)

        def shown(self, value="humidity"):
            """What the app shows now."""
            query = rooms._ROOMS.replace("statement_timestamp()", "%(now)s::timestamptz")
            assert query != rooms._ROOMS
            query = f"SELECT {value} FROM ({query}) AS rooms"  # noqa: S608
            return owner.execute(query, {"now": self.clocks.utc}).fetchone()[0]

        def send(self, *messages, **options):
            count = len(broker.confirmed) + len(messages)
            broker.deliver(*messages, **options)
            wait_until(lambda: len(broker.confirmed) == count)

        def seconds(self, *, marked, table="readings"):
            query = f"SELECT measured_at FROM {table} WHERE clock_was_wrong = %s"  # noqa: S608
            rows = owner.execute(f"{query} ORDER BY 1", [marked])
            return [(time_ - NOW) / timedelta(seconds=1) for (time_,) in rows]

    owner.execute(
        "INSERT INTO rooms (name, humidity_checked_until) VALUES ('bedroom', %s)",
        [NOW - timedelta(days=1)],
    )
    home = Home()
    home.attempts = []
    home.pass_time(0)

    @contextlib.contextmanager
    def open_store():
        home.attempts.append(home.clocks.utc)
        home.database.check()
        yield home.database

    store.open = open_store
    return home


@pytest.mark.parametrize("by", [timedelta(hours=13), timedelta(hours=-13)])
def test_a_room_begins_again_after_the_clock_was_set(home, owner, by):
    owner.execute(
        "UPDATE rooms SET humidity_reset_at = %s, humidity_paused_until = %s",
        [NOW, NOW + timedelta(hours=12)],
    )
    room = "SELECT humidity_reset_at, humidity_paused_until FROM rooms"
    home.start()
    home.send(home.message(0, 70))
    assert owner.execute(room).fetchone() == (NOW, NOW + timedelta(hours=12))
    home.database.down = True  # so both clocks change together for the worker
    home.pass_time(60)
    opened = len(home.attempts)
    wait_until(lambda: len(home.attempts) > opened + 1)
    home.clocks.utc += by
    home.pass_time(0)
    home.database.down = False
    wait_until(lambda: owner.execute(room).fetchone()[1] is None)
    assert owner.execute(room).fetchone()[0] == NOW + timedelta(seconds=60) + by


def test_a_redelivery_never_brings_wrong_readings_back(home, owner):
    """The worker is started again, and gets the same messages twice, at last in their time."""
    home.start()
    times = [7200 + 60 * n for n in range(31)]
    wrong = [home.message(second, 70) for second in times]
    home.send(*wrong)
    home.pass_time(3601)
    wait_until(lambda: home.seconds(marked=True) == times)
    home.start()
    home.send(*wrong)
    assert home.seconds(marked=True) == times
    home.pass_time(5600)  # to 9201, and the clock is trusted again
    home.send(*wrong)
    assert home.seconds(marked=True) == times
    home.send(home.message(9000, 71), home.message(9200, 72))  # these are real
    assert (home.seconds(marked=True), home.seconds(marked=False)) == (times[:-1], [9000, 9200])
    home.pass_time(60)
    checked = "SELECT humidity_checked_until FROM rooms"
    wait_until(lambda: owner.execute(checked).fetchone() == (NOW + timedelta(seconds=9200),))
    assert owner.execute("SELECT count(*) FROM tickets").fetchone() == (0,)


@pytest.mark.parametrize("has_seen_the_wrong_time", [False, True])
@pytest.mark.parametrize("problem", ["lock", "outage before", "outage"])
def test_wrong_times_are_the_same_if_they_are_marked_later(
    home, owner, caplog, problem, has_seen_the_wrong_time
):
    """The clock can be trusted after 3600 seconds, but the marking works only much later. In the
    meantime, the time of a wrong reading comes, and a real one is stored."""
    home.start()
    first = 3600 if has_seen_the_wrong_time else 3900
    home.send(*[home.message(second, 70) for second in (3590, first, first + 1, 20_000)])
    real = [home.message(first + second, 50) for second in (2, 100)]
    if has_seen_the_wrong_time:
        owner.execute("UPDATE rooms SET humidity_checked_until = %s", [NOW + timedelta(days=1)])

    def failed(text):
        wait_until(lambda: any(text in line for line in caplog.messages))
        assert problem == "lock" or "cannot mark" not in caplog.text  # it is only an outage
        caplog.clear()

    if problem == "lock":
        with owner.transaction():
            owner.execute("SELECT FROM rooms FOR NO KEY UPDATE")
            home.pass_time(3600)
            failed("LockNotAvailable")
            home.pass_time(410)
            home.send(*real)  # after one more try
        home.pass_time(1)
    else:
        if problem == "outage before":
            home.database.down = True
            home.pass_time(3500)
            failed("no connection to the database")
            home.pass_time(510)
        else:
            home.pass_time(3500)
            home.send(home.message(3480, 50))
            home.database.down = True
            home.pass_time(100)
            failed("no connection to the database")
            home.pass_time(410)
        home.database.down = False
        home.send(*real)
    wait_until(lambda: home.seconds(marked=True) == [first + 1, 20_000])
    assert home.seconds(marked=False)[-2:] == [first + 2, first + 100]


@pytest.mark.parametrize("locked_for", [0, 4])
def test_a_wrong_reading_is_never_shown_as_the_current_one(home, owner, broker, caplog, locked_for):
    """The app shows readings up to 5 minutes from the future. So this one would be shown from
    second 3610 on, and the rooms are only checked again at second 3659."""
    home.start()
    home.send(home.message(3595, 42), home.message(3910, 90))
    checked = "SELECT humidity_checked_until FROM rooms"
    home.pass_time(3599)
    wait_until(lambda: owner.execute(checked).fetchone() == (NOW + timedelta(seconds=3595),))
    assert home.shown() == 42
    if locked_for:
        with owner.transaction():
            owner.execute("SELECT FROM rooms FOR NO KEY UPDATE")
            for second in range(locked_for):
                home.pass_time(1)
                home.send(home.message(3600 + second, 43))  # does not wait for the lock
            assert home.seconds(marked=True) == []
        # It tried, but not again for each message.
        assert 0 < sum("LockNotAvailable" in line for line in caplog.messages) < locked_for
    home.pass_time(1)
    wait_until(lambda: home.seconds(marked=True) == [3910])
    home.pass_time(30 - locked_for)  # to 3630
    assert home.shown() == (43 if locked_for else 42)


def heating_seconds(home, *, marked):
    return home.seconds(marked=marked, table="heating_readings")


def test_a_redelivery_never_brings_wrong_heating_back(home):
    home.start()
    times = [7200 + 60 * n for n in range(31)]
    wrong = [home.heating(second, 30) for second in times]
    home.send(*wrong, topic=HEATING)
    home.pass_time(3601)
    wait_until(lambda: heating_seconds(home, marked=True) == times)
    home.start()
    home.send(*wrong, topic=HEATING)
    home.pass_time(5600)  # to 9201, and the clock is trusted again
    home.send(*wrong, topic=HEATING)
    assert heating_seconds(home, marked=True) == times
    assert home.shown("target_temperature") is None
    home.send(home.heating(9000, 20), home.heating(9200, 21), topic=HEATING)  # these are real
    assert heating_seconds(home, marked=True) == times[:-1]
    assert heating_seconds(home, marked=False) == [9000, 9200]
    assert home.shown("target_temperature") == 21


@pytest.mark.parametrize("problem", ["lock", "outage"])
def test_wrong_heating_is_the_same_if_it_is_marked_later(home, owner, caplog, problem):
    """The clock can be trusted after 3600 seconds, but the marking works only 400 seconds later. In
    the meantime, the time of wrong values comes, and real ones are stored."""
    home.start()
    wrong = [home.heating(second, 30) for second in (3590, 3601, 3602, 3999, 20_000)]
    home.send(*wrong, topic=HEATING)
    real = [home.heating(second, 20) for second in (3602, 3700)]
    if problem == "lock":
        with owner.transaction():
            owner.execute("SELECT FROM rooms FOR NO KEY UPDATE")
            home.pass_time(3600)
            wait_until(lambda: any("LockNotAvailable" in line for line in caplog.messages))
            home.pass_time(400)
            home.send(*real, topic=HEATING)
        home.pass_time(1)
    else:
        home.pass_time(3500)
        home.send(home.message(3480, 50))
        home.database.down = True
        home.pass_time(100)
        wait_until(lambda: any("no connection" in line for line in caplog.messages))
        home.pass_time(400)
        home.database.down = False
        home.send(*real, topic=HEATING)
    wait_until(lambda: heating_seconds(home, marked=True) == [3601, 3999, 20_000])
    assert heating_seconds(home, marked=False) == [3590, 3602, 3700]
    assert home.shown("target_temperature") == 20


def test_wrong_heating_is_never_shown_as_the_current_one(home):
    home.start()
    home.send(home.heating(3595, 20), home.heating(3602, 30), topic=HEATING)
    home.pass_time(3599)
    assert home.shown("target_temperature") == 20
    home.pass_time(1)
    wait_until(lambda: heating_seconds(home, marked=True) == [3602])
    home.pass_time(5)
    assert home.shown("target_temperature") == 20


def test_late_heating_from_a_wrong_clock_never_counts_after_the_marking(home):
    """It was sent before the clock was corrected, and its time comes in 2 minutes. A sensor may be
    ahead by 5 minutes, but the thermostats use the clock of this computer."""
    home.start()
    home.send(home.heating(3700, 30), topic=HEATING)  # nobody knows yet that its time is wrong
    home.pass_time(3600)
    wait_until(lambda: heating_seconds(home, marked=True) == [3700])
    home.send(home.heating(3720, 30), home.heating(3700, 29), topic=HEATING)
    assert heating_seconds(home, marked=False) == []
    assert heating_seconds(home, marked=True) == [3700]
    home.pass_time(120)
    assert home.shown("target_temperature") is None
    home.send(home.heating(3700, 20), home.heating(3720, 21), topic=HEATING)  # these are real
    assert heating_seconds(home, marked=False) == [3700, 3720]
    assert home.shown("target_temperature") == 21


def light_seconds(owner):
    """The first and the last second of each row, and whether the light was on."""
    rows = owner.execute("SELECT changed_at, confirmed_at, is_on FROM light_states ORDER BY 1")
    second = timedelta(seconds=1)
    return [((first - NOW) / second, (last - NOW) / second, on) for first, last, on in rows]


def light_is_on(home):
    """What the app shows now. None: no light."""
    return next((light["on"] for light in home.shown("lights")), None)


def test_a_redelivery_never_brings_wrong_lights_back(home, owner):
    """Also not if a real state is the same as the wrong one was."""
    home.start()
    wrong = [home.light(7200 + 60 * n, True) for n in range(1, 31)]
    home.send(*wrong, topic=LIGHTS)
    assert light_seconds(owner) == [(7260, 9000, True)]
    home.pass_time(3601)
    wait_until(lambda: light_seconds(owner) == [])
    home.pass_time(4400)  # to 8001
    home.send(*wrong, topic=LIGHTS)
    assert light_is_on(home) is None
    home.send(home.light(7999.5, False), *wrong, topic=LIGHTS)
    assert light_is_on(home) is False
    home.pass_time(60)
    home.send(home.light(8060.5, True), *wrong, topic=LIGHTS)
    assert light_seconds(owner) == [(7999.5, 7999.5, False), (8060.5, 8060.5, True)]
    assert light_is_on(home) is True


@pytest.mark.parametrize("problem", ["lock", "outage"])
def test_no_real_light_is_lost_if_other_things_are_marked_later(home, owner, caplog, problem):
    """The clock can be trusted after 3600 seconds, but the marking of the readings works only 400
    seconds later. The lights never wait for it, and nothing is stored before their deletion."""
    home.start()
    wrong = [home.light(second, True) for second in (3601, 3602, 3999, 20_000)]
    home.send(home.light(3590, False), *wrong, topic=LIGHTS)
    real = [home.light(second, True) for second in (3601.5, 3700, 3999.5)]
    if problem == "lock":
        with owner.transaction():
            owner.execute("SELECT FROM rooms FOR NO KEY UPDATE")
            home.pass_time(3600)
            wait_until(lambda: any("LockNotAvailable" in line for line in caplog.messages))
            home.pass_time(400)
            home.send(*real, *wrong[:3], topic=LIGHTS)
        home.pass_time(1)
    else:
        home.pass_time(3500)
        home.send(home.message(3480, 50))
        home.database.down = True
        home.pass_time(100)
        wait_until(lambda: any("no connection" in line for line in caplog.messages))
        home.pass_time(400)
        home.database.down = False
        home.send(*real, *wrong[:3], topic=LIGHTS)
    expected = [(3590, 3590, False), (3601.5, 3999.5, True)]
    assert light_seconds(owner) == expected
    home.send(home.message(3900, 50))
    assert light_seconds(owner) == expected
    assert light_is_on(home) is True


def test_wrong_lights_are_also_deleted_if_the_worker_is_started_again(home, owner):
    home.start()
    wrong = [home.light(7300 + 60 * n, True) for n in range(31)]
    home.send(home.light(10, False), *wrong, topic=LIGHTS)
    home.pass_time(3000)
    home.start()
    home.send(*wrong, topic=LIGHTS)
    home.pass_time(3599)
    home.send(home.light(6598, False), topic=LIGHTS)
    assert light_is_on(home) is False
    assert (7300, 9100, True) in light_seconds(owner)
    home.pass_time(1)
    wait_until(lambda: light_seconds(owner) == [(10, 10, False), (6598, 6598, False)])
    home.pass_time(2000)
    home.send(*wrong, topic=LIGHTS)
    assert light_seconds(owner) == [(10, 10, False), (6598, 6598, False)]


def test_nothing_is_stored_if_the_wrong_lights_cannot_be_deleted(start, broker, store):
    """Afterwards, nobody could tell them from the real ones."""
    clocks = Clocks()
    _, thread, errors = start(**clocks.options())
    wait_until(lambda: broker.subscribed)
    after_some_messages(broker)
    count = len(broker.confirmed), len(store.saved)
    store.lights_error = psycopg.errors.InsufficientPrivilege("private")
    clocks.pass_time(3600)
    broker.deliver(light_message(0), topic=LIGHTS)
    wait_until(lambda: not thread.is_alive())
    assert [type(error) for error in errors] == [psycopg.errors.InsufficientPrivilege]
    assert (len(broker.confirmed), len(store.saved)) == count


def test_a_wrong_state_of_a_light_is_never_shown_as_the_current_one(home, owner):
    """Also not if its row began at a time that is over now."""
    home.start()
    wrong = [home.light(second, True) for second in range(3000, 3901, 60)]
    home.send(home.light(2990, False), *wrong, topic=LIGHTS)
    for second in (3010, 3599, 3603, 3880, 3910):
        home.pass_time(second - (home.clocks.utc - NOW).total_seconds())
        if second > 3600:
            wait_until(lambda: light_seconds(owner) == [(2990, 2990, False)])
        assert light_is_on(home) is False


def test_the_worker_remembers_only_the_last_lights(start, broker, store, monkeypatch):
    monkeypatch.setattr(worker_module, "MAX_KNOWN_LIGHTS", 3)
    start()
    wait_until(lambda: broker.subscribed)
    messages = [light_message(second) for second in range(5)]
    for message_ in [*messages, *messages[2:], messages[1], messages[2]]:
        count = len(broker.confirmed)
        broker.deliver(message_, topic=LIGHTS)
        wait_until(lambda count=count: len(broker.confirmed) == count + 1)
    seconds = [(light.measured_at - NOW).total_seconds() + 3600 for light in store.saved]
    assert seconds == [0, 1, 2, 3, 4, 1, 2]


def test_a_light_that_was_not_stored_is_not_remembered(start, broker, store):
    start()
    wait_until(lambda: broker.subscribed)
    store.error = psycopg.OperationalError("server is down")
    broker.deliver(light_message(0), topic=LIGHTS)
    wait_until(lambda: store.opened > 2)
    assert broker.confirmed == []
    store.error = None
    wait_until(lambda: len(broker.confirmed) == 1)
    assert [light.light for light in store.saved] == ["Ceiling"]


def test_a_new_change_of_the_clock_begins_again(home, owner, caplog):
    """What was stored before is no longer right, only because the clock was trusted then."""
    home.start()
    home.send(home.message(0, 50))
    with owner.transaction():
        owner.execute("SELECT FROM rooms FOR NO KEY UPDATE")
        home.pass_time(4000)
        wait_until(lambda: any("LockNotAvailable" in line for line in caplog.messages))
        home.send(home.message(3990, 50))
        home.clocks.utc -= timedelta(hours=2)  # to -3200
        wait_until(lambda: any("the clock was set" in line for line in caplog.messages))
    home.pass_time(3601)
    home.send(home.message(390, 50))
    wait_until(lambda: home.seconds(marked=True) == [3990])
    assert home.seconds(marked=False) == [0, 390]


def test_small_corrections_of_the_clock_are_normal():
    clock = ClockWatch()
    assert not clock.steady_since(NOW, 0)
    assert clock.steady_since(NOW + timedelta(seconds=3600 + 50), 3600)
    assert clock.steady_since(NOW + timedelta(seconds=7200 - 50), 7200)
    assert not clock.steady_since(NOW + timedelta(seconds=7300 - 70), 7300)


def test_the_first_moment_of_a_steady_clock_is_known_after_an_outage():
    clock = ClockWatch()
    clock.steady_since(NOW, 100)
    for seconds in (3600, 3601, 90_000):
        moment = NOW + timedelta(seconds=seconds)
        assert clock.steady_since(moment, 100 + seconds) == NOW + timedelta(seconds=3600)


def test_retention_setting():
    assert load_retention({}) == timedelta(days=365)
    assert load_retention({"READINGS_RETENTION_DAYS": ""}) == timedelta(days=365)
    assert load_retention({"READINGS_RETENTION_DAYS": "31"}) == timedelta(days=31)


@pytest.mark.parametrize("value", ["30", "0", "-40", "90.5", "one year", "999999999"])
def test_wrong_retention_is_an_error(value):
    with pytest.raises(SettingsError, match="whole number from 31"):
        load_retention({"READINGS_RETENTION_DAYS": value})

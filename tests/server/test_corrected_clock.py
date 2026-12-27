"""Days on which somebody sets the clock, minute by minute as in the real programs.

Each day is a list of steps. All minutes in the results are real ones, whatever the clock said:

- 75.0: one reading with this humidity, and one minute passes. `[75.0] * 30` is half an hour
- "close", "reopen": what a person does with the newest ticket
- hours(2), minutes(-5): somebody sets the clock, and the worker notices it
"""

import random
from datetime import timedelta

import pytest

from home_control_room.server import humidity_check, sessions, tickets
from home_control_room.server.humidity_check import check_all
from home_control_room.server.readings import Reading, WrongTimes
from home_control_room.server.store import ReadingStore

STEADY = 60  # minutes, as in the worker


def hours(number):
    return timedelta(hours=number)


def minutes(number):
    return timedelta(minutes=number)


class Day:
    def __init__(self, app, worker_db, owner, by, monkeypatch):
        self.app, self.worker_db, self.owner, self.by = app, worker_db, owner, by
        self.store = ReadingStore(worker_db)
        self.monkeypatch = monkeypatch
        self.queries = tickets._TICKETS
        (self.start,) = owner.execute(
            "SELECT date_trunc('minute', now()) - interval '10 days'"
        ).fetchone()
        owner.execute(
            "INSERT INTO rooms (name, humidity_checked_until) VALUES ('bathroom', %s)",
            [self.start - minutes(1)],
        )
        self.minute, self.ahead, self.steady_since = 0, timedelta(), 0
        self.worker_notices = True
        self.delay = 0  # minutes in which the marking fails, after the clock was steady
        self.wrong_times = None
        self.changes = []  # (real minute, "opened" or "closed")

    @property
    def clock(self):
        return self.start + minutes(self.minute) + self.ahead

    def go(self, *steps):
        for step in steps:
            steps = step if isinstance(step, list) else [step]
            for left in range(len(steps), 0, -1):
                # In a long time, the worker is slow. This saves time, and changes no result.
                self._step(steps[-left], check=left < 30 or left % 10 == 0)
        return self

    def _step(self, step, *, check):
        if isinstance(step, timedelta):
            step += timedelta(seconds=7)  # so no two readings have the same time
            before = self.clock
            self.ahead += step
            self.set_clock()
            self.steady_since, self.wrong_times = self.minute, None
            if self.worker_notices:
                self.store.correct_times(before, {})
        elif step == "close":
            self._change(lambda one: tickets.change(
                self.app, self.by, one["id"], {"version": one["version"], "status": "closed"}
            ))  # fmt: skip
        elif step == "reopen":
            self._change(lambda one: tickets.reopen(
                self.app, self.by, one["id"], version=one["version"], reason="Still damp"
            ))  # fmt: skip
        else:
            self.minute += 1
            self.set_clock()
            before, steady = self._count(), self.minute - self.steady_since
            if steady == STEADY:
                self.wrong_times = WrongTimes(self.clock)
            self.add(self.clock, step)
            if self.wrong_times and steady >= STEADY + self.delay:
                self.store.forget_wrong_times(self.wrong_times)
                self.wrong_times = None
            if check and self.wrong_times is None:
                check_all(self.worker_db)
            opened, closed = (new - old for old, new in zip(before, self._count(), strict=True))
            self.changes += [(self.minute, "opened")] * opened + [(self.minute, "closed")] * closed

    def add(self, time, humidity):
        reading = Reading("bathroom", time, 20.0, humidity, 87, -66)
        self.store.save([reading], now=self.clock, wrong_times=self.wrong_times)

    def set_clock(self):
        time = f"'{self.clock.isoformat()}'::timestamptz"
        self.monkeypatch.setattr(humidity_check, "_NOW", f"SELECT {time}")
        queries = self.queries.replace("statement_timestamp()", time)
        self.monkeypatch.setattr(tickets, "_TICKETS", queries)

    def _change(self, change):
        change(self.newest())
        # A few seconds later, so that the next reading is surely after the person.
        self.ahead += timedelta(seconds=1)

    def _count(self):
        return self.owner.execute(
            "SELECT count(*) FILTER (WHERE kind = 'opened'), "
            "count(*) FILTER (WHERE kind = 'closed' AND actor_id IS NULL) FROM ticket_history"
        ).fetchone()

    def newest(self):
        return tickets.page(self.owner, "all", limit=1, before=None)[0]

    @property
    def highest(self):
        return self.newest()["highest_humidity"]

    def opened(self):
        """How many minutes ago the newest ticket was opened, by the time of its reading."""
        return (self.clock - self.newest()["opened_at"]) / minutes(1)

    def newest_status(self):
        return next(
            (one["status"] for one in tickets.page(self.owner, "all", limit=1, before=None)), None
        )

    def room(self):
        return self.owner.execute("SELECT to_jsonb(rooms) FROM rooms WHERE id = 1").fetchone()

    def closed_at(self):
        """When a person closed the first ticket."""
        return self.owner.execute("SELECT min(closed_at) FROM tickets").fetchone()[0]

    def logged_highest(self):
        return self.owner.execute(
            "SELECT (details->'highest_humidity')::float8 FROM audit_log "
            "WHERE action = 'ticket.closed' ORDER BY id DESC LIMIT 1"
        ).fetchone()[0]


@pytest.fixture
def day(app, worker_db, owner, add_user, monkeypatch):
    user = add_user("alex", "admin")
    with app.transaction():
        login = sessions.Login(user, sessions.create(app, user.id))
    return Day(app, worker_db, owner, login, monkeypatch)


HUMID, DRY = 75.0, 55.0
OPENED = [HUMID] * 30  # opens a ticket at minute 22


LATEST = 95  # minutes after the last change of the clock: one hour, and 30 minutes of readings

# What happens after "close" at minute 30, when the clock is set
STEPS = {
    "at once": [],
    "after humid minutes": [HUMID] * 9,
    "after a dry time": [DRY] * 9,
    "directly after one dry minute": [[90.0] * 20, DRY],
}


def go(day, *steps):
    for step in steps:
        day.go(*step) if isinstance(step, list) else day.go(step)


@pytest.mark.parametrize("name", STEPS)
@pytest.mark.parametrize(
    "changes",
    [
        [minutes(5)], [hours(2)], [hours(13)], [minutes(-5)], [minutes(-40)], [hours(-2)],
        [hours(-14)], [hours(2), hours(-2)], [hours(-2), hours(2)], [hours(-2), hours(-2)],
    ],
    ids=str,
)  # fmt: skip
def test_the_check_begins_again_after_the_clock_was_set(day, name, changes):
    """Without a pause, and without readings from before."""
    go(day, OPENED, "close", STEPS[name])
    assert day.changes == [(22, "opened")]
    for change in changes:
        go(day, change, HUMID)
    start = day.minute
    go(day, [HUMID] * LATEST)
    assert [kind for _, kind in day.changes] == ["opened", "opened"]
    assert day.changes[1][0] - start >= 19
    assert day.highest == HUMID


def test_c9_dry_minutes_after_the_clock_was_set_back(day):
    go(day, [DRY] * 3, [HUMID] * 30, "close", [HUMID] * 2, hours(-2), [DRY] * 9)
    assert len(day.changes) == 1
    go(day, [HUMID] * (LATEST - 9))
    assert len(day.changes) == 2


@pytest.mark.parametrize("by", [hours(-6), hours(-14), hours(13)])
def test_c10_a_pause_that_was_over_does_not_come_back(day, by):
    go(day, OPENED, "close", [62.0] * (13 * 60), by, [HUMID] * LATEST)
    assert len(day.changes) == 2


@pytest.mark.parametrize("dry", [[], [HUMID, HUMID, HUMID, DRY]])
def test_c11_nothing_changes_if_the_clock_was_never_wrong(day, dry):
    """Some readings wait for their check while the worker looks for wrong times."""
    go(day, OPENED, "close", [HUMID] * 719)
    assert len(day.changes) == 1
    state = "SELECT to_jsonb(rooms), (SELECT jsonb_agg(tickets) FROM tickets) FROM rooms"
    before = day.owner.execute(state).fetchone()
    for humidity in dry:
        day.minute += 1
        day.set_clock()
        day.add(day.clock, humidity)
    assert day.store.forget_wrong_times(WrongTimes(day.clock)) == 0
    assert day.owner.execute(state).fetchone() == before
    go(day, [HUMID] * 2)
    assert len(day.changes) == 2
    assert day.newest()["opened_at"] - day.closed_at() < hours(12) + minutes(1.1)


def test_a_wrong_message_of_another_room_changes_nothing(day):
    day.owner.execute("INSERT INTO rooms (name) VALUES ('attic')")
    go(day, OPENED, "close", [HUMID] * 9)
    before = day.room()
    day.store.save([Reading("attic", day.clock + hours(1), 20.0, 50.0, 87, -66)], now=day.clock)
    assert day.store.forget_wrong_times(WrongTimes(day.clock)) == 1
    assert day.room() == before


@pytest.mark.parametrize("by", [hours(2), hours(-2), minutes(-40)])
def test_the_same_correction_twice_or_late_does_no_harm(day, by):
    """After a lost connection, nobody knows whether it worked."""
    go(day, [95.0], [DRY] * 60, [70.0] * 45, [93.0], [70.0] * 5)
    old_now = day.clock
    go(day, by)
    ticket, room = day.newest(), day.room()
    assert ticket["highest_humidity"] == 93
    day.store.correct_times(old_now, {})
    assert (day.newest(), day.room()) == (ticket, room)
    day.worker_notices = False
    go(day, 70.0)
    day.store.correct_times(old_now, {})
    assert day.highest == 93
    go(day, [HUMID] * 60, [DRY] * (LATEST - 60))
    assert [kind for _, kind in day.changes] == ["opened", "closed"]


@pytest.mark.parametrize("last", [LATEST, 13 * 60 + 65])
def test_the_worker_did_not_notice_how_the_clock_was_set_back(day, last):
    """It was not running, and finds the wrong times an hour later."""
    day.worker_notices = False
    go(day, OPENED, "close", [HUMID] * 9, hours(-2), [HUMID] * last)
    assert len(day.changes) == 2


@pytest.mark.parametrize("back", [minutes(-40), hours(-2)])
@pytest.mark.parametrize("closing", [["close", [DRY] * 5], [[DRY] * 31]])
def test_old_humid_readings_open_no_ticket_when_their_time_comes_again(day, back, closing):
    go(day, [97.0] * 140, *closing, back, [DRY] * 150)
    assert [kind for _, kind in day.changes].count("opened") == 1


@pytest.mark.parametrize("back", [minutes(-40), hours(-2)])
def test_a_closing_shortly_after_the_clock_was_set_back(day, back):
    """Old readings of the next hour stay without effect, also after the person."""
    go(day, [97.0] * 140, back, [DRY] * 5, "close", [DRY] * 150)
    assert [kind for _, kind in day.changes] == ["opened"]


def test_after_the_system_closed_a_ticket_there_is_no_pause(day):
    go(day, OPENED, [DRY] * 40, hours(2), [HUMID] * 25, [DRY] * 40, hours(-2), [HUMID] * 90)
    kinds = [kind for _, kind in day.changes]
    assert kinds == ["opened", "closed", "opened", "closed", "opened"]


@pytest.mark.parametrize("by", [hours(2), minutes(5), minutes(-5), hours(-2)])
def test_a_reopened_ticket_closes(day, by):
    go(day, OPENED, "close", [DRY] * 20, "reopen", [DRY] * 2, by, [DRY] * LATEST)
    ((_, _), (closed, kind)) = day.changes
    assert kind == "closed"
    assert closed >= 74


@pytest.mark.parametrize("seed", range(20))
def test_on_no_day_a_room_waits_for_ever(day, seed):
    """The clock is set once or twice, by up to 26 hours, at any time of a day with a person."""
    numbers = random.Random(seed)  # noqa: S311
    steps = [
        [DRY] * 60,
        [HUMID] * 40,
        ["close"],
        [HUMID] * 40,
        [DRY] * 15,
        [HUMID] * 40,
        [DRY] * 45,
    ]
    log = (
        "SELECT (SELECT jsonb_agg(h ORDER BY id) FROM ticket_history h), "
        "(SELECT jsonb_agg(a ORDER BY id) FROM audit_log a)"
    )
    for number in sorted(numbers.sample(range(len(steps)), numbers.choice([1, 2])), reverse=True):
        at = numbers.randrange(len(steps[number]) + 1)
        by = minutes(numbers.choice([-1, 1]) * numbers.choice([2, 45, 90, 400, 26 * 60]))
        steps[number : number + 1] = [steps[number][:at], by, steps[number][at:]]
    entries = [], []
    for step in [*steps, [HUMID] * LATEST, "open", [DRY] * LATEST, "closed", [HUMID] * 32, "open"]:
        if step in ("open", "closed"):
            assert (day.newest()["status"] != "closed") == (step == "open")
        elif step == ["close"] and day.newest_status() in (None, "closed"):
            continue  # the ticket did not open in time
        else:
            go(day, step)
        new = [entry or [] for entry in day.owner.execute(log).fetchone()]
        assert [now[: len(before)] for now, before in zip(new, entries, strict=True)] == [*entries]
        entries = new


# --- The highest humidity of an open ticket ---

PEAK = [93.0]


@pytest.mark.parametrize("by", [minutes(5), hours(2), minutes(-5), minutes(-40), hours(-2)])
@pytest.mark.parametrize("before", [True, False])
def test_a_peak_before_and_after_the_clock_was_set_counts(day, by, before):
    """After it was set back, old readings of the same times can hide a new peak for an hour."""
    go(day, [70.0] * 30, PEAK if before else 70.0, by, [70.0] * 65, 70.0 if before else PEAK)
    assert day.highest == 93
    go(day, [70.0] * 70)
    assert day.highest == 93
    go(day, "close")
    assert (day.highest, day.logged_highest()) == (93, 93)


def test_c8_a_peak_directly_after_the_clock_was_set_back(day):
    go(day, [95.0], [DRY] * 35, [70.0] * 45, hours(-3), PEAK, [70.0] * 59)
    assert day.highest == 93
    go(day, [DRY] * 40)
    assert [kind for _, kind in day.changes] == ["opened", "closed"]
    assert (day.highest, day.logged_highest()) == (93, 93)


def test_a_peak_counts_if_the_worker_did_not_notice_how_the_clock_was_set_back(day):
    day.worker_notices = False
    go(day, [70.0] * 30, hours(-2), [70.0] * 61, PEAK)
    assert day.highest == 93


def test_a_short_wrong_time_adds_nothing_from_before_the_ticket(day):
    before = [[DRY] * 200, [95.0], [DRY] * 100, [70.0] * 40]
    go(day, *before, hours(-6), 70.0, hours(6), [70.0] * 2)
    assert day.highest == 70


def test_c12_the_last_old_reading_never_counts(day):
    """It is from before the ticket, and exactly at the time at which the room begins again."""
    go(day, [95.0], minutes(10), [DRY] * 75, [70.0] * 40, hours(-3), [70.0] * 66)
    assert day.highest == 70
    go(day, [DRY] * 35)
    assert day.newest_status() == "closed"
    assert (day.highest, day.logged_highest()) == (70, 70)


@pytest.mark.parametrize("by", [hours(2), hours(-2)])
def test_c13_a_peak_counts_if_the_correction_works_only_later(day, by):
    go(day, [70.0] * 30)
    old_now = day.clock
    day.worker_notices = False
    go(day, by, PEAK, 70.0)
    day.store.correct_times(old_now, {"bathroom": 93.0, "attic": 99.0})
    day.store.correct_times(old_now, {})  # nobody knew whether it worked
    go(day, [70.0] * 70)
    assert day.highest == 93
    go(day, "close")
    assert (day.highest, day.logged_highest()) == (93, 93)


@pytest.mark.parametrize("by", [hours(2), hours(-2)])
def test_c14_the_correction_changes_nothing_that_the_audit_log_has_to_say(day, by):
    stored = "SELECT highest_humidity, version, status FROM tickets"
    go(day, [70.0] * 30, PEAK)
    before = day.owner.execute(stored).fetchone()
    go(day, by, [70.0] * 70)
    assert day.owner.execute(stored).fetchone() == before
    assert day.highest == 93


def test_the_highest_humidity_after_a_reopening(day):
    go(day, [70.0] * 30, "close", hours(-2), [70.0] * 5, "reopen", 70.0, PEAK, [70.0] * 70)
    assert day.highest == 93


# --- The marking works only 40 minutes after the clock could be trusted ---

# 60 minutes after this, the clock can be trusted, and 100 minutes after it, the marking works.
BACK = hours(-3)


@pytest.fixture
def late(day):
    day.delay = 40
    return day


@pytest.mark.parametrize("notices", [True, False])
def test_late_the_room_begins_again_at_the_steady_moment(late, notices):
    late.worker_notices = notices
    late.go(OPENED, "close", [HUMID] * 9, BACK, [HUMID] * 101)
    assert len(late.changes) == 2
    assert late.opened() == pytest.approx(41 - 22, abs=1)


@pytest.mark.parametrize("dry_after", [True, False])
@pytest.mark.parametrize("notices", [True, False])
def test_late_a_person_closes_a_ticket_since_the_steady_moment(late, dry_after, notices):
    """The time of the closing is right. Dry readings from before it do not end the pause."""
    late.worker_notices = notices
    late.go([DRY] * 100, [90.0] * 140, [DRY] * 5, BACK, [HUMID] * 65, [DRY] * 5, "close")
    late.go([HUMID] * 5, DRY if dry_after else HUMID, [HUMID] * 100)
    assert len(late.changes) == (2 if dry_after else 1)
    late.go([HUMID] * 605)  # 711 minutes after the closing
    assert len(late.changes) == (2 if dry_after else 1)
    late.go([HUMID] * 15)
    assert len(late.changes) == 2


@pytest.mark.parametrize("notices", [True, False])
def test_late_a_person_reopens_a_ticket_since_the_steady_moment(late, notices):
    late.worker_notices = notices
    late.go(OPENED, "close", [DRY] * 9, BACK, [DRY] * 80, "reopen", [DRY] * 29)
    assert late.newest()["status"] == "in_progress"  # not closed by the readings before
    late.go([DRY] * 3)
    assert late.newest()["status"] == "closed"


@pytest.mark.parametrize("notices", [True, False])
def test_late_a_peak_since_the_steady_moment_counts(late, notices):
    """Before the ticket, the room was more humid, and the same times come again.

    The old readings of the first 65 minutes can hide a peak, so this one is a little later.
    """
    late.worker_notices = notices
    late.go([95.0] * 5, [DRY] * 115, [70.0] * 45, BACK, [70.0] * 66, PEAK, [70.0] * 60)
    assert late.highest == 93
    late.go("close")
    assert late.logged_highest() == 93


def test_readings_since_the_steady_moment_count_for_the_average(late):
    late.go([50.0] * 240, BACK, [50.0] * 60, [HUMID] * 45)
    assert late.opened() == pytest.approx(45 - 22, abs=1)


def test_a_real_reading_replaces_a_marked_one(day):
    day.go([DRY] * 120, [90.0] * 40, "close")
    wrong = day.clock + minutes(-18.5)
    stored = "SELECT clock_was_wrong, humidity FROM readings WHERE measured_at = %s"
    day.add(wrong, 40.0)
    day.go(HUMID, minutes(-120), [HUMID] * 70)
    assert day.owner.execute(stored, [wrong]).fetchone() == (True, 40)
    day.go([HUMID] * 31)
    assert day.clock > wrong
    day.add(wrong, HUMID)
    assert day.owner.execute(stored, [wrong]).fetchone() == (False, 75)

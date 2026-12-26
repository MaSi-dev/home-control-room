"""Days on which somebody sets the clock, minute by minute as in the real programs.

Each day is a list of steps. All minutes in the results are real ones, whatever the clock said:

- 75.0: one reading with this humidity, and one minute passes. `[75.0] * 30` is half an hour
- "close", "reopen": what a person does with the newest ticket
- hours(2), minutes(-5): somebody sets the clock, and the worker notices it
"""

from datetime import timedelta

import pytest

from home_control_room.server import humidity_check, sessions, tickets
from home_control_room.server.humidity_check import check_all, correct_times, forget_wrong_times

STEADY = 60  # minutes, as in the worker


def hours(number):
    return timedelta(hours=number)


def minutes(number):
    return timedelta(minutes=number)


class Day:
    def __init__(self, app, worker_db, owner, by, monkeypatch):
        self.app, self.worker_db, self.owner, self.by = app, worker_db, owner, by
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
        self.changes = []  # (real minute, "opened" or "closed")

    @property
    def clock(self):
        return self.start + minutes(self.minute) + self.ahead

    def go(self, *steps):
        for step in steps:
            for one in step if isinstance(step, list) else [step]:
                self._step(one)
        return self

    def _step(self, step):
        if isinstance(step, timedelta):
            step += timedelta(seconds=7)  # so no two readings have the same time
            before = self.clock
            self.ahead += step
            self._set_clock()
            self.steady_since = self.minute
            since = before - minutes(self.minute) - hours(1)  # when the computer started
            if self.worker_notices:
                correct_times(self.worker_db, step, since=since, until=before, now=self.clock)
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
            self._set_clock()
            self.add(self.clock, step)
            before = self._count()
            if self.minute - self.steady_since == STEADY:
                forget_wrong_times(self.worker_db, self.clock)
            check_all(self.worker_db)
            opened, closed = (new - old for old, new in zip(before, self._count(), strict=True))
            self.changes += [(self.minute, "opened")] * opened + [(self.minute, "closed")] * closed

    def add(self, time, humidity):
        self.owner.execute("INSERT INTO readings VALUES (1, %s, 20, %s, 87, -66)", [time, humidity])

    def _set_clock(self):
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


# After "close" at minute 30: when does the next ticket open? The answers are real minutes, as a
# range, because up to one hour after the clock was set back, no room is checked.
PAUSES = {
    # The room was dry before the clock was set, so there is no pause any more.
    "dry, then 2 hours forward": ([[DRY] * 9, hours(2)], 50, 62),
    "dry, then 5 minutes forward": ([[DRY] * 9, minutes(5)], 50, 62),
    "humid and dry, then 5 minutes forward": ([[90.0] * 20, DRY, minutes(5)], 50, 73),
    "dry, then 13 hours forward": ([[DRY] * 9, hours(13)], 50, 62),
    "dry, then 2 hours back": ([[DRY] * 9, hours(-2)], 50, 125),
    "dry, then 5 minutes back": ([[DRY] * 9, minutes(-5)], 50, 75),
    "dry, then 40 minutes back": ([[DRY] * 9, minutes(-40)], 50, 125),
    "dry, long after the closing, then 2 hours back": (
        [[HUMID] * 130, DRY, hours(-2)], 170, 250),
    "dry, then forward and back": ([[DRY] * 9, hours(2), HUMID, hours(-2)], 50, 125),
    "dry, then back and forward": ([[DRY] * 9, hours(-2), HUMID, hours(2)], 50, 125),
    "dry, then twice forward": ([[DRY] * 9, hours(2), HUMID, hours(2)], 50, 64),
    "dry, then twice back": ([[DRY] * 9, hours(-2), HUMID, hours(-2)], 50, 126),
    # It becomes dry only afterwards.
    "2 hours forward, then dry": ([hours(2), [DRY] * 9], 50, 62),
    "2 hours back, then dry": ([hours(-2), [DRY] * 9], 50, 125),
    "dry between forward and back": ([hours(2), [DRY] * 9, hours(-2)], 50, 125),
    "dry between back and forward": ([hours(-2), [DRY] * 9, hours(2)], 50, 125),
    # It is never dry: 12 hours after the closing, or at most after the clock was set.
    "2 hours forward": ([[HUMID] * 9, hours(2)], 750, 753),
    "5 minutes forward": ([[HUMID] * 9, minutes(5)], 744, 753),
    "13 hours forward": ([[HUMID] * 9, hours(13)], 750, 753),
    "2 hours back": ([[HUMID] * 9, hours(-2)], 750, 763),
    "40 minutes back": ([[HUMID] * 9, minutes(-40)], 750, 763),
    "5 minutes back": ([[HUMID] * 9, minutes(-5)], 750, 763),
    "forward and back": ([[HUMID] * 9, hours(2), HUMID, hours(-2)], 750, 763),
    "back and forward": ([[HUMID] * 9, hours(-2), HUMID, hours(2)], 750, 763),
}  # fmt: skip


@pytest.mark.parametrize("name", PAUSES)
def test_the_pause_after_a_person(day, name):
    steps, first, last = PAUSES[name]
    day.go(OPENED, "close", *steps)
    assert day.changes == [(22, "opened")]
    while day.minute <= last and len(day.changes) == 1:
        day.go(HUMID)
    assert [kind for _, kind in day.changes] == ["opened", "opened"], "too late"
    assert first <= day.changes[1][0] <= last
    # Nothing from before the person or from before the first dry reading.
    assert day.highest == HUMID


@pytest.mark.parametrize("back", [minutes(-40), hours(-2)])
def test_a_dry_reading_from_before_the_person_does_not_end_the_pause(day, back):
    """After the clock was set back, its time comes again."""
    day.go([DRY] * 100, [90.0] * 40, "close", [HUMID] * 9, back)
    assert len(day.changes) == 1
    day.go([HUMID] * 600)
    assert len(day.changes) == 1


@pytest.mark.parametrize("steps", [[], [hours(2)], [hours(-2)]])
def test_a_closing_shortly_after_the_clock_was_set_back(day, steps):
    """The room was dry before the ticket, and these times are later than the closing."""
    day.go([DRY] * 100, [90.0] * 40, hours(-2), [HUMID] * 5, "close", HUMID, *steps)
    assert len(day.changes) == 1
    day.go([HUMID] * 600)
    assert len(day.changes) == 1
    day.go(DRY, [HUMID] * 25)
    assert len(day.changes) == 2


@pytest.mark.parametrize(("dry", "last"), [([DRY] * 9, 125), ([], 825)])
def test_the_pause_if_the_worker_did_not_notice_how_the_clock_was_set_back(day, dry, last):
    day.worker_notices = False
    day.go(OPENED, "close", dry, hours(-2), [HUMID] * (last - 31 - len(dry)))
    assert len(day.changes) == 2


@pytest.mark.parametrize("back", [minutes(-40), hours(-2)])
@pytest.mark.parametrize("closing", [["close", [DRY] * 5], [[DRY] * 31]])
def test_old_humid_readings_open_no_ticket_when_their_time_comes_again(day, back, closing):
    day.go([97.0] * 140, *closing, back, [DRY] * 150)
    assert [kind for _, kind in day.changes].count("opened") == 1


def test_readings_that_waited_in_the_broker_do_not_end_the_pause(day):
    """The clock is behind, but the collector had sent them earlier, with the right time."""
    day.ahead = hours(-2)
    day.owner.execute("UPDATE rooms SET humidity_checked_until = %s", [day.clock])
    day.go(OPENED)
    closing = day.clock + hours(2)
    day.add(closing - minutes(8.5), DRY)
    day.go("close")
    day.add(closing - minutes(5.5), DRY)
    day.go([HUMID] * 5, hours(2), [HUMID] * 700)
    assert len(day.changes) == 1


def test_after_the_system_closed_a_ticket_there_is_no_pause(day):
    day.go(OPENED, [DRY] * 40, hours(2), [HUMID] * 25, [DRY] * 40, hours(-2), [HUMID] * 90)
    kinds = [kind for _, kind in day.changes]
    assert kinds == ["opened", "closed", "opened", "closed", "opened"]


@pytest.mark.parametrize(
    ("by", "last"), [(hours(2), 85), (minutes(5), 85), (minutes(-5), 95), (hours(-2), 155)]
)
def test_only_readings_after_the_reopening_close_a_ticket(day, by, last):
    day.go(OPENED, "close", [DRY] * 20, "reopen", [DRY] * 2, by, [DRY] * 110)
    ((_, _), (closed, kind)) = day.changes
    assert kind == "closed"
    assert 74 <= closed <= last


# --- The highest humidity of an open ticket ---

PEAK = [93.0]


@pytest.mark.parametrize("by", [minutes(5), hours(2), minutes(-5), minutes(-40), hours(-2)])
@pytest.mark.parametrize("wait", [1, 90])
def test_a_peak_after_the_correction_counts(day, by, wait):
    day.go([70.0] * 30, by, [70.0] * wait, PEAK)
    assert day.highest == 93
    day.go([70.0] * 70)
    assert day.highest == 93
    day.go("close")
    assert (day.highest, day.logged_highest()) == (93, 93)


def test_a_peak_counts_if_the_worker_did_not_notice_how_the_clock_was_set_back(day):
    day.worker_notices = False
    day.go([70.0] * 30, hours(-2), [70.0] * 61, PEAK)
    assert day.highest == 93


def test_a_peak_after_the_correction_counts_when_the_system_closes_the_ticket(day):
    day.go([70.0] * 30, hours(-2), [70.0] * 70, PEAK, [DRY] * 40)
    assert [kind for _, kind in day.changes] == ["opened", "closed"]
    assert (day.highest, day.logged_highest()) == (93, 93)


@pytest.mark.parametrize("by", [minutes(5), hours(2)])
def test_a_peak_from_before_a_correction_forward_still_counts(day, by):
    day.go([70.0] * 30, PEAK, by, [70.0] * 70)
    assert day.highest == 93


def test_a_peak_that_is_marked_as_wrong_does_not_count(day):
    day.go([70.0] * 30, PEAK, hours(-2), [70.0] * 70)
    assert day.highest == 70


def test_a_short_wrong_time_adds_nothing_from_before_the_ticket(day):
    day.go([95.0], [DRY] * 300, [70.0] * 40, hours(-6), [70.0], hours(6), [70.0], PEAK)
    assert day.highest == 93


def test_the_highest_humidity_after_a_reopening(day):
    day.go([70.0] * 30, "close", hours(-2), [70.0] * 5, "reopen", [70.0], PEAK, [70.0] * 70)
    assert day.highest == 93

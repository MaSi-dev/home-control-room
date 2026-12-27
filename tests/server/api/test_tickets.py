from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import psycopg
import pytest
from support.browser import Browser, problem
from support.fake_broker import wait_until

from home_control_room.server import sessions, tickets
from home_control_room.server.humidity import Limits, Opening
from home_control_room.server.tickets import TARGETS

ALEX, SAM = {"id": 1, "display_name": "Alex"}, {"id": 2, "display_name": "Sam"}


def add_ticket(connection, room="bathroom", *, minutes_ago=0):
    """Open a ticket like the worker. Return its ID."""
    connection.execute("INSERT INTO rooms (name) VALUES (%s) ON CONFLICT DO NOTHING", [room])
    room_id, time = connection.execute(
        "SELECT id, now() - %s * interval '1 minute' FROM rooms WHERE name = %s",
        [minutes_ago, room],
    ).fetchone()
    limits = Limits(Decimal(65), Decimal(60), 30)
    with connection.transaction():
        opening = Opening(time, time - limits.duration, Decimal("71.2"))
        return tickets.open_for_room(connection, room_id, limits, opening)["id"]


@pytest.fixture
def ticket(worker_db):
    return add_ticket(worker_db)


def without_history(ticket):
    return {name: value for name, value in ticket.items() if name != "history"}


def log(owner):
    return owner.execute(
        "SELECT actor_id, action, target, details FROM audit_log WHERE action LIKE 'ticket.%' "
        "ORDER BY id"
    ).fetchall()


def test_a_new_ticket_follows_the_contract(resident, ticket):
    body = resident.get("/api/tickets/1").json()
    opened = datetime.fromisoformat(body["opened_at"])
    assert datetime.fromisoformat(body.pop("due_at")) == opened + timedelta(hours=24)
    (entry,) = body.pop("history")
    assert entry == {
        "id": 1,
        "time": body["opened_at"],
        "actor": None,
        "kind": "opened",
        "changes": {},
        "text": None,
    }
    assert body == {
        "id": 1,
        "number": "INC-000001",
        "kind": "humidity",
        "room": {"id": 1, "name": "bathroom"},
        "status": "new",
        "priority": "medium",
        "assignee": None,
        "opened_at": body["opened_at"],
        "overdue": False,
        "reopened_at": None,
        "closed_at": None,
        "version": 1,
        "details": {
            "open_above": 65.0,
            "close_below": 60.0,
            "minutes": 30,
            "highest_humidity": 71.2,
        },
    }
    (room,) = resident.get("/api/rooms").json()["items"]
    assert room["open_ticket"] == {"id": 1, "number": "INC-000001"}


def test_both_roles_handle_tickets(admin, resident, owner, ticket):
    body = {"version": 1, "status": "in_progress", "assignee_id": 1}
    changed = resident.patch("/api/tickets/1", body).json()
    assert (changed["status"], changed["assignee"], changed["version"]) == ("in_progress", ALEX, 2)
    commented = resident.post("/api/tickets/1/comments", {"text": " Window is open now.\r\n"})
    assert commented.status_code == 201
    closed = admin.patch("/api/tickets/1", {"version": 3, "status": "closed", "priority": "low"})
    ticket = closed.json()
    assert (ticket["status"], ticket["version"]) == ("closed", 4)
    history = [
        (one["actor"], one["kind"], one["changes"], one["text"]) for one in ticket["history"]
    ]
    assert history == [
        (None, "opened", {}, None),
        (SAM, "changed", {"status": ["new", "in_progress"], "assignee": [None, "Alex"]}, None),
        (SAM, "comment", {}, "Window is open now."),
        (ALEX, "closed", {"status": ["in_progress", "closed"], "priority": ["medium", "low"]},
         None),
    ]  # fmt: skip
    assert ticket["closed_at"] == ticket["history"][-1]["time"]
    assert resident.get("/api/rooms").json()["items"][0]["open_ticket"] is None

    room = {"number": "INC-000001", "room": "bathroom"}
    # Two people can have the same name, so the audit log also has the ID.
    ticket["history"][1]["changes"]["assignee_id"] = [None, 1]
    more = {"closed": {"highest_humidity": 71.2}}  # not stored before
    assert log(owner) == [
        (None, "ticket.opened", "ticket:1", room),
        *(
            (one["actor"]["id"], f"ticket.{name}", "ticket:1",
             room | ({"changes": one["changes"]} if one["changes"] else {}) | more.get(name, {}))
            for name, one in zip(
                ("changed", "commented", "closed"), ticket["history"][1:], strict=True
            )
        ),
    ]  # fmt: skip
    # Exactly this, and nowhere the text of the comment.
    assert "Window" not in str(owner.execute("SELECT * FROM audit_log").fetchall())


@pytest.mark.parametrize("old", ["new", "in_progress", "on_hold"])
@pytest.mark.parametrize("new", ["new", "in_progress", "on_hold", "closed"])
def test_every_status_can_follow_another(resident, owner, ticket, old, new):
    owner.execute("UPDATE tickets SET status = %s", [old])
    answer = resident.patch("/api/tickets/1", {"version": 1, "status": new})
    assert answer.status_code == 200
    assert answer.json()["status"] == new
    assert answer.json()["version"] == (1 if old == new else 2)
    assert (answer.json()["closed_at"] is not None) == (new == "closed")


@pytest.mark.parametrize("priority", TARGETS)
def test_the_priority_decides_the_target_time(resident, owner, worker_db, priority):
    hours = {"critical": 4, "high": 8, "medium": 24, "low": 72}[priority]
    add_ticket(worker_db, minutes_ago=hours * 60 - 1)
    body = resident.patch("/api/tickets/1", {"version": 1, "priority": priority}).json()
    due_at, opened_at = (datetime.fromisoformat(body[name]) for name in ("due_at", "opened_at"))
    assert due_at - opened_at == timedelta(hours=hours)
    assert body["overdue"] is False
    owner.execute("UPDATE tickets SET opened_at = opened_at - interval '2 minutes'")
    assert resident.get("/api/tickets").json()["items"][0]["overdue"] is True
    resident.patch("/api/tickets/1", {"version": body["version"], "status": "closed"})
    assert resident.get("/api/tickets/1").json()["overdue"] is False


def test_an_old_version_is_a_conflict(admin, resident, owner, ticket):
    assert admin.patch("/api/tickets/1", {"version": 1, "priority": "high"}).status_code == 200
    before = resident.get("/api/tickets/1").json()
    for version in (1, 3):
        answer = resident.patch("/api/tickets/1", {"version": version, "status": "closed"})
        assert problem(answer) == (409, "conflict")
        # Also if it would change nothing: the person does not see the current ticket.
        answer = resident.patch("/api/tickets/1", {"version": version, "priority": "high"})
        assert problem(answer) == (409, "conflict")
    assert resident.get("/api/tickets/1").json() == before
    # A comment does not need the version, but makes a new one.
    assert resident.post("/api/tickets/1/comments", {"text": "Hello"}).json()["version"] == 3
    answer = admin.patch("/api/tickets/1", {"version": 2, "status": "closed"})
    assert problem(answer) == (409, "conflict")


@pytest.mark.parametrize(
    "body", [{}, {"status": "new"}, {"priority": "medium", "assignee_id": None, "status": "new"}]
)
def test_a_request_that_changes_nothing_adds_no_entry(resident, owner, ticket, body):
    before = resident.get("/api/tickets/1").json()
    answer = resident.patch("/api/tickets/1", {"version": 1, **body})
    assert (answer.status_code, answer.json()) == (200, before)
    assert len(log(owner)) == 1


def test_a_closed_ticket_can_only_get_comments(resident, ticket):
    resident.patch("/api/tickets/1", {"version": 1, "status": "closed"})
    for change in ({"status": "new"}, {"priority": "low"}, {"assignee_id": 1}):
        answer = resident.patch("/api/tickets/1", {"version": 2, **change})
        assert problem(answer) == (409, "conflict")
    answer = resident.post("/api/tickets/1/comments", {"text": "It was the shower."})
    assert (answer.status_code, answer.json()["version"]) == (201, 3)
    assert answer.json()["status"] == "closed"


# --- Reopen ---

REOPEN = {"version": 2, "reason": "The wall is still damp."}


@pytest.fixture
def closed(resident, ticket):
    resident.patch("/api/tickets/1", {"version": 1, "status": "closed"})


def test_both_roles_reopen_a_ticket_with_a_reason(admin, resident, owner, closed):
    before = resident.get("/api/tickets/1").json()
    answer = resident.post("/api/tickets/1/reopen", REOPEN | {"reason": " The wall\r\nis damp. "})
    after = answer.json()
    assert answer.status_code == 200
    entry = after["history"][-1]
    changed = {
        "status": "in_progress",
        "closed_at": None,
        "reopened_at": entry["time"],
        "version": 3,
    }
    assert without_history(after) == without_history(before) | changed | {"due_at": after["due_at"]}
    changes = {"status": ["closed", "in_progress"]}
    assert (entry["actor"], entry["kind"], entry["changes"], entry["text"]) == (
        SAM, "reopened", changes, "The wall\nis damp."
    )  # fmt: skip
    assert after["history"][:-1] == before["history"]
    assert resident.get("/api/rooms").json()["items"][0]["open_ticket"]["id"] == 1
    # The log knows who and when, but not the reason.
    details = {"number": "INC-000001", "room": "bathroom", "changes": changes}
    assert log(owner)[-1] == (2, "ticket.reopened", "ticket:1", details)
    assert "damp" not in str(owner.execute("SELECT * FROM audit_log").fetchall())

    # The same again, by the other role. Afterwards, the ticket is a normal one.
    admin.patch("/api/tickets/1", {"version": 3, "status": "closed"})
    again = admin.post("/api/tickets/1/reopen", REOPEN | {"version": 4}).json()
    assert [one["kind"] for one in again["history"]] == [
        "opened", "closed", "reopened", "closed", "reopened"
    ]  # fmt: skip
    change = admin.patch("/api/tickets/1", {"version": 5, "status": "new", "priority": "low"})
    assert (change.status_code, change.json()["version"]) == (200, 6)


@pytest.mark.parametrize("priority", TARGETS)
def test_the_target_time_counts_from_the_reopening(resident, owner, ticket, priority):
    owner.execute(
        "UPDATE tickets SET status = 'closed', opened_at = now() - interval '30 days', "
        "counts_from = now() - interval '31 days', closed_at = now() - interval '29 days', "
        "priority = %s",
        [priority],
    )
    body = resident.post("/api/tickets/1/reopen", REOPEN | {"version": 1}).json()
    due_at, reopened_at = (datetime.fromisoformat(body[name]) for name in ("due_at", "reopened_at"))
    assert due_at - reopened_at == TARGETS[priority]
    assert body["overdue"] is False
    owner.execute("UPDATE tickets SET reopened_at = reopened_at - %s", [TARGETS[priority]])
    assert resident.get("/api/tickets/1").json()["overdue"] is True


def test_only_a_closed_ticket_can_be_reopened(resident, owner, ticket):
    before = resident.get("/api/tickets/1").json()
    for status in ("new", "in_progress", "on_hold"):
        owner.execute("UPDATE tickets SET status = %s", [status])
        answer = resident.post("/api/tickets/1/reopen", REOPEN | {"version": 1})
        assert problem(answer) == (409, "conflict")
    owner.execute("UPDATE tickets SET status = 'new'")
    assert resident.get("/api/tickets/1").json() == before


def test_reopening_needs_the_current_version(resident, closed):
    resident.post("/api/tickets/1/comments", {"text": "Look again tomorrow."})
    assert problem(resident.post("/api/tickets/1/reopen", REOPEN)) == (409, "conflict")
    answer = resident.post("/api/tickets/1/reopen", REOPEN | {"version": 3})
    assert (answer.status_code, answer.json()["version"]) == (200, 4)


def test_a_room_with_another_open_ticket_keeps_that_one(resident, owner, worker_db, closed):
    add_ticket(worker_db)
    before = resident.get("/api/tickets/1").json()
    answer = resident.post("/api/tickets/1/reopen", REOPEN)
    assert problem(answer) == (409, "room_has_open_ticket")
    assert resident.get("/api/tickets/1").json() == before
    assert log(owner)[-1][1] == "ticket.opened"
    # The open ticket of another room does not matter.
    resident.patch("/api/tickets/2", {"version": 1, "status": "closed"})
    add_ticket(worker_db, "bedroom")
    assert resident.post("/api/tickets/1/reopen", REOPEN).status_code == 200


@pytest.mark.parametrize(
    ("body", "fields"),
    [
        ({}, {"version": "required", "reason": "required"}),
        ({"version": 2}, {"reason": "required"}),
        ({"version": "2", "reason": "x"}, {"version": "invalid"}),
        ({"version": 2, "reason": " \n "}, {"reason": "too_short"}),
        ({"version": 2, "reason": "x" * 2001}, {"reason": "too_long"}),
        ({"version": 2, "reason": None}, {"reason": "invalid"}),
        ({"version": 2, "reason": "a\x00b"}, {"reason": "invalid"}),
        ({"version": 2, "reason": "a\rb"}, {"reason": "invalid"}),
        ({"version": 2, "reason": "x", "status": "new"}, {"status": "invalid"}),
    ],
)
def test_wrong_reopenings(resident, closed, body, fields):
    answer = resident.post("/api/tickets/1/reopen", body)
    assert problem(answer) == (422, "invalid")
    assert answer.json()["error"]["fields"] == fields
    assert resident.get("/api/tickets/1").json()["status"] == "closed"


@pytest.mark.parametrize("version", [0, -1, 2**40])
def test_a_version_that_never_existed_is_a_conflict(resident, closed, version):
    answer = resident.post("/api/tickets/1/reopen", {"version": version, "reason": "x"})
    assert problem(answer) == (409, "conflict")


def test_a_reason_keeps_its_lines_and_tabs(resident, closed):
    answer = resident.post("/api/tickets/1/reopen", REOPEN | {"reason": "\r\nOne\r\n\tTwo\n"})
    assert answer.json()["history"][-1]["text"] == "One\n\tTwo"


def test_the_longest_reason_is_plain_text(resident, closed):
    text = "<b>x</b>".ljust(2000, "ä")
    answer = resident.post("/api/tickets/1/reopen", REOPEN | {"reason": text})
    assert answer.json()["history"][-1]["text"] == text


def test_the_assignee_must_be_active(admin, resident, ticket, add_user):
    add_user("robin", active=False)
    for user_id in (3, 99, 0):
        answer = admin.patch("/api/tickets/1", {"version": 1, "assignee_id": user_id})
        assert problem(answer) == (422, "invalid")
        assert answer.json()["error"]["fields"] == {"assignee_id": "invalid"}
    assert admin.patch("/api/tickets/1", {"version": 1, "assignee_id": 2}).json()["assignee"] == SAM
    admin.patch("/api/users/2", {"active": False})
    # Sam stays, and nobody has to choose someone else to save another change.
    body = {"version": 2, "assignee_id": 2, "status": "on_hold"}
    assert admin.patch("/api/tickets/1", body).json()["assignee"] == SAM
    ticket = admin.patch("/api/tickets/1", {"version": 3, "assignee_id": None}).json()
    assert ticket["assignee"] is None
    assert ticket["history"][-1]["changes"] == {"assignee": ["Sam", None]}


@pytest.mark.parametrize(
    ("body", "field", "code"),
    [
        ({"status": "closed"}, "version", "required"),
        ({"version": "1", "status": "closed"}, "version", "invalid"),
        ({"version": None}, "version", "invalid"),
        ({"version": 1, "status": "open"}, "status", "invalid"),
        ({"version": 1, "status": None}, "status", "invalid"),
        ({"version": 1, "priority": "urgent"}, "priority", "invalid"),
        ({"version": 1, "priority": None}, "priority", "invalid"),
        ({"version": 1, "assignee_id": "1"}, "assignee_id", "invalid"),
        ({"version": 1, "assignee_id": 10**12}, "assignee_id", "invalid"),
        ({"version": 1, "opened_at": "2030-01-01T12:00:00Z"}, "opened_at", "invalid"),
        ({"version": 1, "number": "INC-1"}, "number", "invalid"),
    ],
)
def test_wrong_changes(resident, ticket, body, field, code):
    before = resident.get("/api/tickets/1").json()
    answer = resident.patch("/api/tickets/1", body)
    assert problem(answer) == (422, "invalid")
    assert answer.json()["error"]["fields"] == {field: code}
    assert resident.get("/api/tickets/1").json() == before


@pytest.mark.parametrize(
    ("text", "code"),
    [("", "too_short"), (" \n ", "too_short"), ("x" * 2001, "too_long"), (None, "invalid"),
     (7, "invalid"), ("a\x00b", "invalid"), ("a\x1bb", "invalid")],
)  # fmt: skip
def test_wrong_comments(resident, ticket, text, code):
    answer = resident.post("/api/tickets/1/comments", {"text": text})
    assert problem(answer) == (422, "invalid")
    assert answer.json()["error"]["fields"] == {"text": code}


@pytest.mark.parametrize(
    "text",
    ["x" * 2000, "<b>not bold</b> & <script>", "First line\n\tsecond", "Fenster öffnen 🪟"],
)
def test_comments_are_plain_text(resident, ticket, text):
    answer = resident.post("/api/tickets/1/comments", {"text": text})
    assert answer.json()["history"][-1]["text"] == text


def test_lists_and_pages(resident, owner, worker_db):
    for number in range(1, 8):
        add_ticket(worker_db, f"room_{number}")
    owner.execute("UPDATE tickets SET status = 'closed', closed_at = now() WHERE id IN (2, 5)")

    def ids(query=""):
        page = resident.get(f"/api/tickets{query}").json()
        return [one["id"] for one in page["items"]], page["next"]

    assert ids() == ids("?state=open") == ([7, 6, 4, 3, 1], None)
    assert ids("?state=closed") == ([5, 2], None)
    assert ids("?state=all") == ([7, 6, 5, 4, 3, 2, 1], None)
    assert ids("?limit=2") == ([7, 6], "6")
    assert ids("?limit=2&before=6") == ([4, 3], "3")
    assert ids("?limit=2&before=3") == ([1], None)
    assert ids("?limit=5") == ([7, 6, 4, 3, 1], None)
    assert ids("?before=" + "9" * 18)[0] == [7, 6, 4, 3, 1]
    first = resident.get("/api/tickets").json()["items"][0]
    assert first == without_history(resident.get("/api/tickets/7").json())


@pytest.mark.parametrize(
    ("query", "field"),
    [("state=new", "state"), ("state=", "state"), ("limit=0", "limit"), ("limit=201", "limit"),
     ("before=x", "before"), ("before=-1", "before"), ("before=" + "9" * 30, "before")],
)  # fmt: skip
def test_wrong_pages(resident, query, field):
    answer = resident.get(f"/api/tickets?{query}")
    assert problem(answer) == (422, "invalid")
    assert answer.json()["error"]["fields"] == {field: "invalid"}


@pytest.mark.parametrize("ticket_id", ["2", "0", "-1", "x", "9" * 30])
def test_missing_tickets(resident, ticket, ticket_id):
    address = f"/api/tickets/{ticket_id}"
    assert problem(resident.get(address)) == (404, "not_found")
    assert problem(resident.patch(address, {"version": 1})) == (404, "not_found")
    assert problem(resident.post(f"{address}/comments", {"text": "x"})) == (404, "not_found")
    assert problem(resident.post(f"{address}/reopen", REOPEN)) == (404, "not_found")


# --- Limits of a room ---

LIMITS = {"open_above": 70.5, "close_below": 55, "minutes": 45}


def test_an_admin_changes_the_limits_of_one_room(admin, owner, worker_db, ticket):
    add_ticket(worker_db, "bedroom")
    answer = admin.put("/api/rooms/1/limits", LIMITS)
    rooms = admin.get("/api/rooms").json()["items"]
    assert (answer.status_code, answer.json()) == (200, rooms[0])
    assert rooms[0]["limits"] == LIMITS
    assert rooms[1]["limits"] == {"open_above": 65.0, "close_below": 60.0, "minutes": 30}
    assert admin.get("/api/tickets/1").json()["details"]["open_above"] == 65
    admin.put("/api/rooms/1/limits", LIMITS)  # changes nothing
    admin.put("/api/rooms/1/limits", LIMITS | {"minutes": 5})
    entries = owner.execute(
        "SELECT actor_id, target, details FROM audit_log WHERE action = 'room.limits_changed' "
        "ORDER BY id"
    ).fetchall()
    first = {"open_above": [65.0, 70.5], "close_below": [60.0, 55.0], "minutes": [30, 45]}
    assert entries == [
        (1, "room:1", {"changes": first}),
        (1, "room:1", {"changes": {"minutes": [45, 5]}}),
    ]


@pytest.mark.parametrize(
    "limits",
    [
        {"open_above": 95, "close_below": 30, "minutes": 5},
        {"open_above": 30.1, "close_below": 30, "minutes": 240},
    ],
)
def test_the_widest_limits(admin, ticket, limits):
    assert admin.put("/api/rooms/1/limits", limits).json()["limits"] == limits


@pytest.mark.parametrize(
    ("change", "fields"),
    [
        ({"open_above": 95.1}, {"open_above": "invalid"}),
        ({"close_below": 29.9}, {"close_below": "invalid"}),
        ({"minutes": 4}, {"minutes": "invalid"}),
        ({"minutes": 241}, {"minutes": "invalid"}),
        ({"minutes": 30.5}, {"minutes": "invalid"}),
        ({"open_above": 65.55}, {"open_above": "invalid"}),
        ({"open_above": "65"}, {"open_above": "invalid"}),
        ({"open_above": 55}, {"open_above": "invalid", "close_below": "invalid"}),
        ({"open_above": 54}, {"open_above": "invalid", "close_below": "invalid"}),
        ({"other": 1}, {"other": "invalid"}),
    ],
)
def test_wrong_limits(admin, ticket, change, fields):
    answer = admin.put("/api/rooms/1/limits", LIMITS | change)
    assert problem(answer) == (422, "invalid")
    assert answer.json()["error"]["fields"] == fields
    assert admin.get("/api/rooms").json()["items"][0]["limits"]["open_above"] == 65


def test_all_limits_are_needed(admin, ticket):
    answer = admin.put("/api/rooms/1/limits", {})
    assert answer.json()["error"]["fields"] == dict.fromkeys(LIMITS, "required")


def test_limits_of_a_missing_room(admin):
    assert problem(admin.put("/api/rooms/1/limits", LIMITS)) == (404, "not_found")


def test_a_resident_reads_the_limits_but_does_not_change_them(resident, ticket):
    assert problem(resident.put("/api/rooms/1/limits", LIMITS)) == (403, "forbidden")
    assert resident.get("/api/rooms").json()["items"][0]["limits"]["open_above"] == 65


def test_two_people_at_once_do_not_overwrite_each_other(api, admin, resident, ticket):
    """The version decides, not who is faster."""
    browsers = [admin, resident, Browser(api).log_in("sam"), Browser(api).log_in("alex")]
    changes = [{"priority": "high"}, {"priority": "low"}, {"status": "on_hold"},
               {"status": "closed"}]  # fmt: skip
    with ThreadPoolExecutor(4) as threads:
        answers = list(
            threads.map(
                lambda one: one[0].patch("/api/tickets/1", {"version": 1, **one[1]}),
                zip(browsers, changes, strict=True),
            )
        )
    assert sorted(answer.status_code for answer in answers) == [200, 409, 409, 409]
    assert len(admin.get("/api/tickets/1").json()["history"]) == 2


@pytest.mark.parametrize("kind", ["closed", "changed", "comment", "reopened"])
def test_the_time_of_a_change_is_after_the_wait_for_others(resident, owner, ticket, kind):
    """Otherwise the history says that a person was faster than somebody who came first."""
    actions = {
        "closed": lambda: resident.patch("/api/tickets/1", {"version": 1, "status": "closed"}),
        "changed": lambda: resident.patch("/api/tickets/1", {"version": 1, "priority": "high"}),
        "comment": lambda: resident.post("/api/tickets/1/comments", {"text": "Hello"}),
        "reopened": lambda: resident.post("/api/tickets/1/reopen", REOPEN | {"version": 1}),
    }
    if kind == "reopened":
        owner.execute("UPDATE tickets SET status = 'closed', closed_at = now()")
    with ThreadPoolExecutor(1) as threads:
        with owner.transaction():
            owner.execute("SELECT FROM tickets FOR UPDATE")
            answer = threads.submit(actions[kind])
            wait_until(
                lambda: owner.execute(
                    "SELECT FROM pg_stat_activity WHERE datname = current_database() "
                    "AND wait_event_type = 'Lock'"
                ).fetchall()
            )
            (before,) = owner.execute("SELECT clock_timestamp()").fetchone()
        assert answer.result().is_success
    row = owner.execute(
        "SELECT ticket_history.time, audit_log.time, "
        "coalesce(closed_at, reopened_at, ticket_history.time) "
        "FROM ticket_history, audit_log, tickets "
        "ORDER BY ticket_history.id DESC, audit_log.id DESC LIMIT 1"
    ).fetchone()
    assert all(time >= before for time in row)
    assert row[0] == row[2]  # closed or reopened at the same moment in both places


@pytest.mark.parametrize("request_", ["GET", "PATCH", "nothing", "comment", "reopen"])
def test_the_ticket_and_its_history_are_from_the_same_moment(
    resident, owner, ticket, monkeypatch, request_
):
    """Another change arrives between the two queries. Each change is one version and one entry."""
    history = tickets.history
    status = "new"
    if request_ == "reopen":
        resident.patch("/api/tickets/1", {"version": 1, "status": "closed"})
        status = "in_progress"

    def slow_history(connection, ticket_id):
        try:
            with owner.transaction():
                owner.execute("SET LOCAL lock_timeout = '100ms'")
                tickets.close(owner, tickets.get(owner, 1), datetime.now(UTC))
        except psycopg.errors.LockNotAvailable:
            pass  # it has to wait, which is right too
        return history(connection, ticket_id)

    monkeypatch.setattr(tickets, "history", slow_history)
    if request_ == "GET":
        answer = resident.get("/api/tickets/1")
    elif request_ == "reopen":
        answer = resident.post("/api/tickets/1/reopen", REOPEN)
    elif request_ == "comment":
        answer = resident.post("/api/tickets/1/comments", {"text": "Hello"})
    else:
        body = {"version": 1} | ({"priority": "high"} if request_ == "PATCH" else {})
        answer = resident.patch("/api/tickets/1", body)
    body = answer.json()
    assert (body["status"], len(body["history"])) == (status, body["version"])


def test_the_answer_to_new_limits_is_what_was_saved(admin, owner, ticket, monkeypatch):
    """Another admin is a moment later."""
    change_by = sessions.change_by

    @contextmanager
    def then_another_change(*arguments, **options):
        with change_by(*arguments, **options) as user:
            yield user
        owner.execute("UPDATE rooms SET humidity_minutes = 200")

    monkeypatch.setattr(sessions, "change_by", then_another_change)
    assert admin.put("/api/rooms/1/limits", LIMITS).json()["limits"] == LIMITS

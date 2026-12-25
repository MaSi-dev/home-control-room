from datetime import UTC, datetime, timedelta

import pytest

from home_control_room.server.room_status import room_status

NOW = datetime(2030, 1, 1, 12, tzinfo=UTC)
FRESH = timedelta(seconds=30)
JUST_BEFORE = timedelta(minutes=10) - timedelta(microseconds=1)
LIMIT = timedelta(minutes=10)
FUTURE = timedelta(minutes=-1)  # the clock was corrected


@pytest.mark.parametrize(
    ("latest", "rejected", "status"),
    [
        (None, None, "no_data"),
        (None, LIMIT, "no_data"),
        (None, FRESH, "suspicious"),
        (FRESH, None, "ok"),
        (JUST_BEFORE, None, "ok"),
        (FUTURE, None, "ok"),
        (LIMIT, None, "silent"),
        (timedelta(days=400), None, "silent"),
        (FRESH, FRESH, "suspicious"),
        (FRESH, JUST_BEFORE, "suspicious"),
        (FRESH, FUTURE, "suspicious"),
        (FRESH, LIMIT, "ok"),
        (LIMIT, FRESH, "suspicious"),
        (LIMIT, LIMIT, "silent"),
    ],
)
def test_first_true_status_wins(latest, rejected, status):
    """The arguments are how long ago each event was. See the table in docs/api.md."""
    result = room_status(
        latest_at=latest and NOW - latest, last_rejected_at=rejected and NOW - rejected, now=NOW
    )
    assert result == status
    assert f"{result}" == status  # as text for the API

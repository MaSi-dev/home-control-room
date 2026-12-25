import json
from pathlib import Path

from home_control_room.server.api.openapi import description

FILE = Path(__file__).parents[3] / "docs" / "openapi.json"


def test_the_file_is_up_to_date():
    assert FILE.read_text(encoding="utf-8") == description(), (
        "run: uv run python -m home_control_room.server.api.openapi"
    )


def test_it_describes_what_we_really_answer():
    api = json.loads(description())
    schemas = api["components"]["schemas"]
    assert "HTTPValidationError" not in schemas
    assert "password_hash" not in json.dumps(api)
    assert set(schemas["History"]["properties"]) == {
        "range",
        "from",
        "to",
        "step_seconds",
        "points",
    }
    names = [one["operationId"] for path in api["paths"].values() for one in path.values()]
    assert len(names) == len(set(names))

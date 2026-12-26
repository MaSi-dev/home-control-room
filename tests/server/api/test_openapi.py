import json
import re
from pathlib import Path

from home_control_room.server.api.openapi import description

ROOT = Path(__file__).parents[3]
FILE = ROOT / "docs" / "openapi.json"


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


# Names that are different in web/src/api/types.ts.
OTHER_NAMES = {"Page": "AuditPage"}


def test_the_types_of_the_web_app_fit():
    """They are written by hand. This compares the names of all fields, and all fixed values."""
    api = json.loads(description())
    schemas = api["components"]["schemas"]
    source = (ROOT / "web" / "src" / "api" / "types.ts").read_text(encoding="utf-8")
    source = re.sub(r"/\*.*?\*/", "", source, flags=re.DOTALL)

    interfaces = re.findall(
        r"^export interface (\w+)(?:<\w+>)?(?: extends (\w+))? \{\n(.*?)^\}", source, re.M | re.S
    )
    assert len(interfaces) == source.count("export interface") > 15
    bodies = {name: body for name, _, body in interfaces}
    for name, base, own in interfaces:
        body = bodies.get(base, "") + own
        # Fields of the interface itself have two spaces. A `?` means that it can be missing.
        fields = re.findall(r"^  (\w+)(\??):", body, re.MULTILINE)
        schema = schemas[OTHER_NAMES.get(name, name)]
        assert {field for field, _ in fields} == set(schema["properties"]), name
        required = {field for field, optional in fields if not optional}
        assert required == set(schema.get("required", [])), name

    (state,) = (
        one["schema"]
        for one in api["paths"]["/api/tickets"]["get"]["parameters"]
        if one["name"] == "state"
    )
    values = {
        "ErrorCode": schemas["Error"]["properties"]["code"],
        "Role": schemas["User"]["properties"]["role"],
        "RoomStatus": schemas["Room"]["properties"]["status"],
        "MouldRisk": schemas["Climate"]["properties"]["mould_risk"]["anyOf"][0],
        "HeatingStatus": schemas["Heating"]["properties"]["status"],
        "LightStatus": schemas["Light"]["properties"]["status"],
        "HistoryRange": schemas["History"]["properties"]["range"],
        "TicketState": state,
        "TicketStatus": schemas["Ticket"]["properties"]["status"],
        "Priority": schemas["Ticket"]["properties"]["priority"],
    }
    unions = dict(re.findall(r'^export type (\w+) =(\s*\|?\s*".*?);', source, re.M | re.S))
    assert set(unions) == set(values)
    for name, union in unions.items():
        assert set(re.findall(r'"(\w+)"', union)) == set(values[name]["enum"]), name

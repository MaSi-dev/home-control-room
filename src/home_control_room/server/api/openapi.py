"""Write docs/openapi.json. Run it in the main folder after each change of the API:

python -m home_control_room.server.api.openapi
"""

import json
from pathlib import Path

from home_control_room.server.api.app import create_api

FILE = Path("docs/openapi.json")


def description() -> str:
    return json.dumps(create_api().openapi(), indent=2, ensure_ascii=False) + "\n"


if __name__ == "__main__":
    FILE.write_text(description(), encoding="utf-8")
    print(f"Wrote {FILE}")

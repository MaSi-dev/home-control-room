"""The health check of the container. It imports little, because it runs all the time."""

import http.client
import os
import sys

from home_control_room.server.api.settings import load_settings

PORT = 8080


def main() -> int:
    host = load_settings(os.environ).origins[0].partition("://")[2]
    connection = http.client.HTTPConnection("127.0.0.1", PORT, timeout=8)
    try:
        connection.request("GET", "/api/health", headers={"Host": host})
        return 0 if connection.getresponse().status == 200 else 1
    except OSError:
        return 1


if __name__ == "__main__":
    sys.exit(main())

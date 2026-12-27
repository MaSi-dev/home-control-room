"""The health check of the container. It imports little, because it runs all the time."""

import http.client
import os
import socket
import sys

from home_control_room.server.api.settings import load_settings

PORT = 8080
TIMEOUT = 8  # seconds


def main() -> int:
    settings = load_settings(os.environ)
    connection = http.client.HTTPConnection("127.0.0.1", PORT, timeout=TIMEOUT)
    try:
        if settings.socket:
            connection.sock = socket.socket(socket.AF_UNIX)
            connection.sock.settimeout(TIMEOUT)
            connection.sock.connect(settings.socket)
        host = settings.origins[0].partition("://")[2]
        connection.request("GET", "/api/health", headers={"Host": host})
        return 0 if connection.getresponse().status == 200 else 1
    except OSError:
        return 1
    finally:
        connection.close()


if __name__ == "__main__":
    sys.exit(main())

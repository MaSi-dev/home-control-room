"""An invented Bosch controller for the test with containers. For them, it is a neighbour in the
home network. It prints each request that it gets.

Usage: python bosch_controller.py FOLDER            run it with the certificates of this folder
       python bosch_controller.py FOLDER --create   only create the certificates
"""

import sys
import time
from pathlib import Path

from home_control_room.collectors.bosch import client, pairing
from home_control_room.collectors.bosch.simulator import (
    Certificates,
    Simulator,
    create_certificates,
)


def main() -> None:
    folder = Path(sys.argv[1])
    if "--create" in sys.argv:
        create_certificates(folder)
        return
    certificates = Certificates(
        folder / "root.crt", folder / "chain.crt", folder / "controller.key"
    )
    ports = (pairing.PORT, client.PORT)
    with Simulator(certificates, address="0.0.0.0", ports=ports) as controller:  # noqa: S104
        shown = 0
        while True:
            time.sleep(0.1)
            for request in controller.requests[shown:]:
                print(request.method, request.path, flush=True)
                shown += 1


if __name__ == "__main__":
    main()

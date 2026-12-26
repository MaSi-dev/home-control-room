"""An invented IKEA gateway for the test with containers. For them, it is a neighbour in the home
network. It prints each request that it gets. The signal USR1 switches its light "Ceiling".

Usage: python tradfri_gateway.py ADDRESS   answers must come from this address, or they get lost
"""

import signal
import sys
import time

from home_control_room.collectors.tradfri.coap import GET
from home_control_room.collectors.tradfri.lights import IS_ON, LAMPS
from home_control_room.collectors.tradfri.pairing import POST
from home_control_room.collectors.tradfri.session import PORT
from home_control_room.collectors.tradfri.simulator import Simulator

CEILING = 65537
METHODS = {GET: "GET", POST: "POST"}


def main() -> None:
    with Simulator(address=sys.argv[1], port=PORT, change_interval=None) as gateway:
        lamp = gateway.devices[CEILING][LAMPS][0]
        signal.signal(signal.SIGUSR1, lambda *_: lamp.update({IS_ON: 1 - lamp[IS_ON]}))
        shown = 0
        while True:
            time.sleep(0.1)
            for request in gateway.requests[shown:]:
                method = METHODS.get(request.code, request.code)
                print(method, "/" + "/".join(request.path), flush=True)
                shown += 1


if __name__ == "__main__":
    main()

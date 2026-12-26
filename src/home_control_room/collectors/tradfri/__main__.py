"""Allow `python -m home_control_room.collectors.tradfri`."""

import sys

from home_control_room.collectors.tradfri.cli import main

sys.exit(main())

"""Allow `python -m home_control_room.collectors.govee`."""

import sys

from home_control_room.collectors.govee.cli import main

sys.exit(main())

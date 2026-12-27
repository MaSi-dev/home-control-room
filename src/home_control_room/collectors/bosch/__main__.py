"""Allow `python -m home_control_room.collectors.bosch`."""

import sys

from home_control_room.collectors.bosch.cli import main

sys.exit(main())

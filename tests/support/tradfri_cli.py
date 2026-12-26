"""The real pairing command, for a test in a real terminal. Only the folder, the port, the check of
the address and one waiting time are different, because the simulator runs on this computer.

Usage: python tradfri_cli.py FOLDER PORT
"""

import sys
from pathlib import Path

from home_control_room.collectors.tradfri import cli, dialog, settings
from home_control_room.collectors.tradfri.session import Times


def main():
    folder, port = Path(sys.argv[1]), int(sys.argv[2])
    cli.FOLDER = folder
    dialog.is_home_address = settings.is_home_address = lambda address: address == "127.0.0.1"
    dialog.pair.__kwdefaults__.update(port=port, times=Times(connect=1.0))
    sys.exit(cli.main(["--pair"]))


if __name__ == "__main__":
    main()

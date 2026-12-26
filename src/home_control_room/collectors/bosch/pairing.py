"""Introduce this program to the controller, once.

This is the only module that sends something the controller keeps: our certificate, and our name.
It uses another port than everything else, and works only for a short time after somebody has
pressed the button of the controller.
"""

import base64
import os
import secrets
import subprocess
from pathlib import Path

from home_control_room.collectors.bosch.connection import (
    ROOT,
    ClientFiles,
    Connection,
    ControllerError,
    RequestRefused,
)
from home_control_room.collectors.bosch.settings import client_files
from home_control_room.mqtt import SettingsError

PORT = 8443
CLIENTS = "/smarthome/clients"
ALLOWED = frozenset({("POST", CLIENTS)})
TIMEOUT = 20.0  # seconds
VALID_DAYS = 3650

# Bosch demands this start for programs that are not from Bosch.
PREFIX = "oss_home_control_room_"
# The role with the fewest rights that Bosch offers. It can still change devices.
ROLE = "ROLE_RESTRICTED_CLIENT"


class WrongPassword(ControllerError):
    """The controller did not accept the system password."""


def create_client(folder: Path) -> str:
    """Make a new key and certificate in the folder. Return our name for the controller."""
    client = PREFIX + secrets.token_hex(4)
    files = client_files(folder, client)
    command = ["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-sha256"]
    command += ["-days", str(VALID_DAYS), "-subj", f"/CN={client}"]
    command += ["-keyout", str(files.key), "-out", str(files.certificate)]
    try:
        # With this mask, nobody else can read the files at any moment.
        subprocess.run(command, check=True, capture_output=True, umask=0o077)  # noqa: S603
    except (OSError, subprocess.CalledProcessError) as error:
        raise SettingsError(f"openssl cannot create a key: {type(error).__name__}") from None
    for file in (files.key, files.certificate):
        os.chmod(file, 0o400)
    return client


def find_controller(
    address: str, files: ClientFiles, *, port: int = PORT, root: Path = ROOT
) -> str:
    """Check the certificate of the controller and return its ID. This sends no request."""
    connection = Connection(address, port, files, controller_id=None, allowed=(), root=root)
    try:
        return connection.connect()
    finally:
        connection.close()


def register(
    address: str,
    files: ClientFiles,
    *,
    controller_id: str,
    password: str,
    port: int = PORT,
    root: Path = ROOT,
) -> None:
    """Send our certificate. The password goes only to the controller with this ID."""
    client = files.certificate.stem
    begin, *lines, end = files.certificate.read_text(encoding="ascii").splitlines()
    document = {
        "@type": "client",
        "id": client,
        "name": client,
        "primaryRole": ROLE,
        # The controller accepts only this form, with the content on one line.
        "certificate": f"{begin}\r{''.join(lines)}\r{end}",
    }
    headers = {"Systempassword": base64.b64encode(password.encode()).decode()}
    connection = Connection(
        address, port, files, controller_id=controller_id, allowed=ALLOWED, root=root
    )
    try:
        connection.request("POST", CLIENTS, document, headers=headers, timeout=TIMEOUT)
    except RequestRefused as error:
        if error.status == 401:
            raise WrongPassword("it did not accept the system password") from None
        raise
    finally:
        connection.close()

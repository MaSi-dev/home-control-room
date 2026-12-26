"""What the dialogs of `deploy/server.sh pair-bosch` and `pair-ikea` have in common."""

import ipaddress


class Cancelled(Exception):
    """The user, or a failed step, has ended the dialog. The text says what to do next."""


def is_home_address(text: str) -> bool:
    """Whether this can be the address of a device in the home network."""
    try:
        address = ipaddress.IPv4Address(text)
    except ValueError:
        return False
    return (
        address.is_private
        and not address.is_loopback
        and not address.is_link_local
        and not address.is_unspecified
        and not address.is_reserved
    )


def printable(name: object, otherwise: str) -> str:
    """Return a name from a device without what could change the terminal."""
    text = "".join(c for c in name if c.isprintable()).strip() if isinstance(name, str) else ""
    return text or otherwise


def agrees(question: str, *, default: bool = True) -> bool:
    while True:
        answer = input(f"{question} [{'Y/n' if default else 'y/N'}]: ").strip().casefold()
        if answer in ("", "y", "yes", "n", "no"):
            return default if not answer else answer.startswith("y")

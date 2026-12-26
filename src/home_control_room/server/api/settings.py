"""Settings of the API from the environment."""

from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

from home_control_room.mqtt import SettingsError

DEFAULT_ORIGIN = "http://localhost:8080"
_DEFAULT_PORTS = {"http": 80, "https": 443}


@dataclass(frozen=True, slots=True)
class Settings:
    origins: tuple[str, ...]  # the addresses at which people open the web app
    web_folder: Path | None
    socket: str | None  # the Unix socket for the proxy. Without it, the API listens on a port


def load_settings(environment: Mapping[str, str]) -> Settings:
    origins = environment.get("HCR_PUBLIC_ORIGINS", "").split() or [DEFAULT_ORIGIN]
    folder = environment.get("HCR_WEB_FOLDER", "")
    return Settings(
        origins=tuple(_origin(text) for text in origins),
        web_folder=Path(folder) if folder else None,
        socket=environment.get("HCR_API_SOCKET") or None,
    )


def _origin(text: str) -> str:
    """Return the origin exactly as a browser writes it."""
    help_text = f"HCR_PUBLIC_ORIGINS: {text!r} is not an address like https://home.example"
    try:
        parts = urlsplit(text)
        port = parts.port
    except ValueError:
        raise SettingsError(help_text) from None
    host = parts.hostname
    if parts.scheme not in _DEFAULT_PORTS or not host or not host.isascii():
        raise SettingsError(help_text)
    if parts.path or parts.query or parts.fragment or "@" in parts.netloc:
        raise SettingsError(help_text)
    if parts.scheme == "http" and host not in ("localhost", "127.0.0.1", "::1"):
        # Everyone in the network could read the passwords, and browsers refuse the cookie.
        raise SettingsError(f"HCR_PUBLIC_ORIGINS: {text!r} needs https")
    host = f"[{host}]" if ":" in host else host
    return f"{parts.scheme}://{host}" + (
        f":{port}" if port and port != _DEFAULT_PORTS[parts.scheme] else ""
    )

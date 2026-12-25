"""Deliver the files of the web app.

All files are read once at the start. A request can only choose one of them, so no path can
lead to another file on the disk.
"""

import hashlib
import logging
from pathlib import Path

from starlette.requests import Request
from starlette.responses import Response

from home_control_room.server.errors import Refused

# Not from the system, because each system has another list.
TYPES = {
    ".css": "text/css; charset=utf-8",
    ".html": "text/html; charset=utf-8",
    ".ico": "image/x-icon",
    ".js": "text/javascript; charset=utf-8",
    ".json": "application/json",
    ".png": "image/png",
    ".svg": "image/svg+xml",
    ".txt": "text/plain; charset=utf-8",
    ".webmanifest": "application/manifest+json",
    ".woff2": "font/woff2",
}

logger = logging.getLogger(__name__)


class WebApp:
    def __init__(self, folder: Path | None) -> None:
        self._files: dict[str, tuple[bytes, dict[str, str]]] = {}
        if folder is None or not folder.is_dir():
            logger.warning("the web app is missing, only the API works")
            return
        for file in sorted(folder.rglob("*")):
            path = file.relative_to(folder)
            hidden = any(part.startswith(".") for part in path.parts)
            if file.is_file() and not file.is_symlink() and not hidden and file.suffix in TYPES:
                self._files[f"/{path.as_posix()}"] = _load(file, path)
        if "/index.html" in self._files:
            self._files["/"] = self._files["/index.html"]

    async def answer(self, request: Request) -> Response:
        """There is no page for unknown paths, because the app uses only `/`."""
        found = self._files.get(request.scope["path"])
        if found is None:
            raise Refused("not_found", "There is nothing at this address.")
        content, headers = found
        if request.headers.get("if-none-match") == headers["ETag"]:
            return Response(status_code=304, headers=headers)
        return Response(content, headers=headers)


def _load(file: Path, path: Path) -> tuple[bytes, dict[str, str]]:
    content = file.read_bytes()
    # The names in this folder change with their content. All others must be checked each time.
    is_versioned = path.parts[0] == "assets"
    return content, {
        "Content-Type": TYPES[file.suffix],
        "Cache-Control": "public, max-age=31536000, immutable" if is_versioned else "no-cache",
        "ETag": f'"{hashlib.sha256(content).hexdigest()[:32]}"',
    }

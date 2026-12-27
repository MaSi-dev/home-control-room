"""An invented controller with three rooms, for the demo and the tests.

It speaks HTTPS like a real one, with invented certificates that nobody else trusts. So the demo
uses the same program as a real home, from the pairing to the message. It records every request,
and the tests use this to prove that nothing else was ever sent.
"""

import base64
import json
import random
import socket
import ssl
import subprocess
import threading
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import TracebackType
from typing import Self

from home_control_room.collectors.bosch.client import (
    DEVICES,
    LONG_POLLING,
    NO_SUBSCRIPTION,
    POLL,
    ROOMS,
    SERVICES,
    SUBSCRIBE,
    UNSUBSCRIBE,
)
from home_control_room.collectors.bosch.pairing import CLIENTS

CONTROLLER_ID = "00-00-5e-00-53-10"  # from the range for examples
PASSWORD = "invented password"  # noqa: S105 - not a real one
CHANGE_INTERVAL = 10.0  # seconds
MAX_REQUEST = 100_000  # bytes

# Our own settings for openssl, so that the certificates do not depend on those of the computer.
OPENSSL_SETTINGS = """
[req]
distinguished_name = name
[name]
[authority]
basicConstraints = critical, CA:TRUE
keyUsage = critical, keyCertSign, cRLSign
subjectKeyIdentifier = hash
authorityKeyIdentifier = keyid
[controller]
basicConstraints = critical, CA:FALSE
keyUsage = critical, digitalSignature
subjectKeyIdentifier = hash
authorityKeyIdentifier = keyid
"""


@dataclass(frozen=True, slots=True)
class Certificates:
    root: Path  # what our program must trust
    chain: Path  # what the controller sends: its own certificate, and the one in between
    key: Path


def create_certificates(folder: Path, controller_id: str = CONTROLLER_ID) -> Certificates:
    """Create a root, an authority in between and a controller, like those of Bosch."""
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "openssl.cnf").write_text(OPENSSL_SETTINGS)
    issue(folder, "root", "Simulated root", "authority", issuer=None)
    issue(folder, "issuing", "Simulated issuing", "authority", issuer="root")
    issue(folder, "controller", controller_id, "controller", issuer="issuing")
    chain = folder / "chain.crt"
    chain.write_text("".join((folder / f"{n}.crt").read_text() for n in ("controller", "issuing")))
    return Certificates(folder / "root.crt", chain, folder / "controller.key")


def issue(folder: Path, name: str, common_name: str, kind: str, *, issuer: str | None) -> None:
    """Create NAME.key and NAME.crt. Without an issuer, it signs itself."""
    config = ["-config", "openssl.cnf"]
    key = ["-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:prime256v1", "-nodes"]
    key += ["-keyout", f"{name}.key", "-subj", f"/CN={common_name}"]
    if issuer is None:
        openssl(folder, "req", "-x509", *key, "-days", "3650", "-extensions", kind, *config,
                "-out", f"{name}.crt")  # fmt: skip
        return
    openssl(folder, "req", "-new", *key, *config, "-out", f"{name}.csr")
    openssl(folder, "x509", "-req", "-in", f"{name}.csr", "-CA", f"{issuer}.crt",
            "-CAkey", f"{issuer}.key", "-set_serial", str(random.getrandbits(64)),
            "-days", "365", "-extfile", "openssl.cnf", "-extensions", kind,
            "-out", f"{name}.crt")  # fmt: skip


def openssl(folder: Path, *arguments: str) -> None:
    subprocess.run(["openssl", *arguments], cwd=folder, check=True, capture_output=True)  # noqa: S603, S607


@dataclass
class SimulatedRoom:
    identifier: str
    name: str
    temperature: float
    target: float
    valves: int

    def devices(self) -> list[dict]:
        thermostats = [f"hdm:ZigBee:{self.identifier}-{n}" for n in range(1, self.valves + 1)]
        return [
            self._device(self.control, "ROOM_CLIMATE_CONTROL", TARGET_SERVICES),
            *(self._device(name, "TRV_GEN2", THERMOSTAT_SERVICES) for name in thermostats),
        ]

    @property
    def control(self) -> str:
        return f"roomClimateControl_{self.identifier}"

    def _device(self, name: str, model: str, services: list[str]) -> dict:
        return {
            "@type": "device",
            "id": name,
            "deviceModel": model,
            "roomId": self.identifier,
            "name": f"Invented {model}",
            "serial": "invented serial number",
            "status": "AVAILABLE",
            "deviceServiceIds": services,
        }

    def services(self) -> list[dict]:
        # Text, as in the documentation of Bosch. All other values are numbers.
        target = {"setpointTemperature": f"{self.target:.1f}", "operationMode": "AUTOMATIC"}
        temperature = {"temperature": round(self.temperature, 1)}
        services = [
            service(self.control, "RoomClimateControl", "climateControlState", target),
            service(self.control, "TemperatureLevel", "temperatureLevelState", temperature),
        ]
        for number, device in enumerate(self.devices()[1:]):
            position = max(self.position - 7 * number, 0)
            services += [
                service(device["id"], "TemperatureLevel", "temperatureLevelState", temperature),
                service(device["id"], "ValveTappet", "valveTappetState", {"position": position}),
                service(device["id"], "BatteryLevel", "batteryLevelState", {}),
            ]
        return services

    @property
    def position(self) -> int:
        """The colder the room, the more the valves open."""
        return round(min(max(20 + 40 * (self.target - self.temperature), 0), 100))

    def drift(self, rng: random.Random) -> None:
        self.temperature += 0.05 * (self.target - self.temperature) + rng.gauss(0, 0.06)


TARGET_SERVICES = ["RoomClimateControl", "TemperatureLevel"]
THERMOSTAT_SERVICES = ["TemperatureLevel", "ValveTappet", "BatteryLevel"]


def service(device: str, name: str, kind: str, state: dict) -> dict:
    return {
        "@type": "DeviceServiceData",
        "id": name,
        "deviceId": device,
        "state": {"@type": kind, **state},
        "path": f"/devices/{device}/services/{name}",
    }


def simulated_rooms() -> list[SimulatedRoom]:
    """The same rooms as those of the simulated humidity sensors. All values are invented."""
    return [
        SimulatedRoom("hz_1", "Schlafzimmer", 18.3, 18.0, valves=1),
        SimulatedRoom("hz_2", "Wohnzimmer", 21.2, 21.5, valves=2),
        SimulatedRoom("hz_3", "Bad", 22.6, 23.0, valves=1),
    ]


@dataclass(frozen=True, slots=True)
class Request:
    method: str
    path: str
    call: str | None  # the method of long polling
    headers: dict[str, str] = field(repr=False)


class Simulator:
    """Both servers of a controller, on free ports. Use it in a `with` block."""

    def __init__(
        self,
        certificates: Certificates,
        *,
        address: str = "127.0.0.1",
        ports: tuple[int, int] = (0, 0),  # for the pairing, and for the rest
        change_interval: float | None = CHANGE_INTERVAL,  # None: values change only on request
        max_wait: float = 30.0,  # seconds
    ) -> None:
        self.rooms = simulated_rooms()
        self.requests: list[Request] = []
        self.clients: list[dict] = []  # who was paired
        self.button_pressed = True
        self.max_wait = max_wait
        self._certificates = certificates
        self._change_interval = change_interval
        self._subscriptions: dict[str, list[dict]] = {}
        self._changed = threading.Condition()
        self._stopped = threading.Event()
        self._rng = random.Random()  # noqa: S311 - not used for security

        self._api_context = self._context()
        # Only somebody with a known certificate gets a connection.
        self._api_context.verify_mode = ssl.CERT_REQUIRED
        self._pairing = _Server((address, ports[0]), self, self._context(), CLIENTS)
        self._api = _Server((address, ports[1]), self, self._api_context, None)
        self.pairing_port = self._pairing.server_address[1]
        self.port = self._api.server_address[1]

    def _context(self) -> ssl.SSLContext:
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.load_cert_chain(self._certificates.chain, self._certificates.key)
        return context

    def __enter__(self) -> Self:
        for server in (self._pairing, self._api):
            threading.Thread(target=server.serve_forever, args=(0.05,), daemon=True).start()
        if self._change_interval is not None:
            threading.Thread(target=self._live, daemon=True).start()
        return self

    def __exit__(
        self,
        error_type: type[BaseException] | None,
        error: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        self._stopped.set()
        with self._changed:
            self._changed.notify_all()
        for server in (self._pairing, self._api):
            server.shutdown()
            server.server_close()

    def _live(self) -> None:
        while not self._stopped.wait(self._change_interval):
            for room in self.rooms:
                room.drift(self._rng)
                self.send(*room.services())

    def send(self, *events: dict) -> None:
        """Tell all subscribers about a change."""
        with self._changed:
            for news in self._subscriptions.values():
                news.extend(events)
            self._changed.notify_all()

    def forget_subscriptions(self) -> None:
        """Like after a day, or after a restart."""
        with self._changed:
            self._subscriptions.clear()
            self._changed.notify_all()

    @property
    def subscriptions(self) -> int:
        return len(self._subscriptions)

    def answer(self, method: str, path: str, document: object) -> tuple[int, object]:
        """Return the status and the content of an answer."""
        match method, path:
            case "GET", _ if path == ROOMS:
                rooms = self.rooms
                return 200, [{"@type": "room", "id": r.identifier, "name": r.name} for r in rooms]
            case "GET", _ if path == DEVICES:
                return 200, [device for room in self.rooms for device in room.devices()]
            case "GET", _ if path == SERVICES:
                return 200, [service for room in self.rooms for service in room.services()]
            case "POST", _ if path == LONG_POLLING:
                return 200, [self._call(call) for call in document]
        return 404, {}

    def pair(self, document: dict, password: str) -> int:
        """Accept a new client. Return the status of the answer."""
        if base64.b64decode(password) != PASSWORD.encode():
            return 401
        begin, body, end = document["certificate"].split("\r")
        lines = [begin, *(body[i : i + 64] for i in range(0, len(body), 64)), end, ""]
        self._api_context.load_verify_locations(cadata="\n".join(lines))
        self.clients.append(document)
        return 201

    def _call(self, call: dict) -> dict:
        method, parameters = call["method"], call["params"]

        def answer(result: object) -> dict:
            return {"jsonrpc": "2.0", "result": result}

        with self._changed:
            if method == SUBSCRIBE:
                identifier = f"simulated-{self._rng.getrandbits(32):08x}"
                self._subscriptions[identifier] = []
                return answer(identifier)
            (name, *_) = parameters
            if method == POLL and name in self._subscriptions:
                self._changed.wait_for(
                    lambda: self._stopped.is_set() or self._subscriptions.get(name, True),
                    min(parameters[1], self.max_wait),
                )
                if name in self._subscriptions:
                    news, self._subscriptions[name] = self._subscriptions[name], []
                    return answer(news)
            elif method == UNSUBSCRIBE and name in self._subscriptions:
                del self._subscriptions[name]
                return answer(None)
        return {"jsonrpc": "2.0", "error": {"code": NO_SUBSCRIPTION, "message": "simulated"}}


class _Server(ThreadingHTTPServer):
    """One HTTPS server. `only_path` makes it the one for the pairing."""

    daemon_threads = True
    block_on_close = False

    def __init__(
        self,
        address: tuple[str, int],
        simulator: Simulator,
        context: ssl.SSLContext,
        only_path: str | None,
    ) -> None:
        super().__init__(address, _Handler)
        self.simulator = simulator
        self.context = context
        self.only_path = only_path

    def get_request(self) -> tuple[socket.socket, object]:
        connection, address = super().get_request()
        if self.only_path and not self.simulator.button_pressed:
            connection.close()
            raise OSError("a real controller also accepts no connection now")
        # The thread of the connection does the rest, so that nobody can hold up the others.
        connection.settimeout(60)
        return (
            self.context.wrap_socket(connection, server_side=True, do_handshake_on_connect=False),
            address,
        )

    def handle_error(self, request: object, client_address: object) -> None:
        """Somebody who hangs up, or has no known certificate, is normal here."""


class _Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server: _Server

    def handle_one_request(self) -> None:
        self.raw_requestline = self.rfile.readline(1000)
        if not self.raw_requestline:
            self.close_connection = True
            return
        if not self.parse_request():
            return
        # For every method, also those that a real controller would use to change a device.
        length = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(min(length, MAX_REQUEST))
        document = json.loads(body) if body else None
        simulator = self.server.simulator
        call = document[0]["method"] if self.path == LONG_POLLING and document else None
        simulator.requests.append(Request(self.command, self.path, call, dict(self.headers)))
        if self.server.only_path is None:
            status, answer = simulator.answer(self.command, self.path, document)
        elif (self.command, self.path) == ("POST", self.server.only_path):
            status, answer = simulator.pair(document, self.headers.get("Systempassword", "")), {}
        else:
            status, answer = 404, {}
        data = answer if isinstance(answer, bytes) else json.dumps(answer).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)
        self.wfile.flush()

    def log_message(self, *arguments: object) -> None:
        """Nobody needs a log of the simulator."""

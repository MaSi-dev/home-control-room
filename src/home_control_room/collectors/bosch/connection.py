"""The encrypted connection to a Bosch Smart Home Controller.

Everything that this package sends goes through `Connection.request`, which refuses each request
that is not in the list of its user. Three things must be true before anything is sent:

1. The certificate comes from the certificate authority of Bosch for these controllers. We trust
   only its root, and not the authorities of the system. The controller sends the certificate in
   between itself. Bosch also publishes that one, but only a version that expired in 2025.
2. The certificate is valid now.
3. It belongs to the controller that was paired. The authority alone would accept any controller,
   also one that somebody else has bought.

Python cannot do the third check, because the certificate contains no address and no host name. So
`check_hostname` is off, and `connect` compares the ID of the controller, which is the common name
(CN) in its certificate. The pairing shows this ID to the user.
"""

import contextlib
import hashlib
import http.client
import json
import re
import socket
import ssl
import threading
from collections.abc import Collection, Mapping
from dataclasses import dataclass
from pathlib import Path

from home_control_room.mqtt import SettingsError

# "Smart Home Controller Productive Root CA", valid until 2035-08-14, from
# https://github.com/BoschSmartHome/bosch-shc-api-docs/tree/master/best_practice
ROOT = Path(__file__).with_name("root_ca.crt")
ROOT_SHA256 = "cad747fb4825bd5b7edae56586c981b7563b30f7feeb1273c0e552fe8bc1e335"

CONNECT_TIMEOUT = 10.0  # seconds
MAX_ANSWER = 4_000_000  # bytes; a large home has a few hundred devices, with some 100 bytes each

# The numbers that OpenSSL gives to violations of the standard which it finds only with
# VERIFY_X509_STRICT, for example a certificate that does not name the key of its issuer.
_STRICT_ERRORS = range(80, 95)

# Usually like a network address, with dashes. Bosch does not promise this.
_CONTROLLER_ID = re.compile(r"[A-Za-z0-9._:-]{1,64}")


class ControllerError(Exception):
    """The controller cannot be used now. The text never contains an address, ID or name."""


class CertificateError(ControllerError):
    """Nobody has proved to be the right controller. Nothing was sent."""


class _Dropped(ControllerError):
    """The other side closed the connection instead of an answer."""


class RequestRefused(ControllerError):
    """The controller answered with an error."""

    def __init__(self, status: int) -> None:
        super().__init__(f"it answered with the error {status}")
        self.status = status


@dataclass(frozen=True, slots=True)
class ClientFiles:
    """Our own certificate and its key. The controller knows us by them."""

    certificate: Path
    key: Path


class Connection:
    """One connection. After an error it is closed, and the next request opens a new one."""

    def __init__(
        self,
        address: str,
        port: int,
        files: ClientFiles,
        *,
        controller_id: str | None,  # None: not known yet, only for the pairing
        allowed: Collection[tuple[str, str]],  # methods and paths
        root: Path = ROOT,
    ) -> None:
        self._address = address
        self._port = port
        self._controller_id = controller_id
        self._allowed = allowed
        self._context = _create_context(files, root)
        self._http: http.client.HTTPSConnection | None = None
        # The same socket as in `_http`, which forgets it before the end of some answers.
        self._socket: ssl.SSLSocket | None = None
        self._interrupted = False
        self._lock = threading.Lock()

    def connect(self) -> str:
        """Open the connection, check the controller and return its ID. This sends no request."""
        self.close()
        connection = http.client.HTTPSConnection(
            self._address, self._port, timeout=CONNECT_TIMEOUT, context=self._context
        )
        # Otherwise Python would connect again by itself, without our check of the ID.
        connection.auto_open = 0
        try:
            connection.connect()
            found = _controller_id(connection.sock.getpeercert())
            if self._controller_id not in (None, found):
                raise CertificateError("this is not the controller that was paired")
        except ssl.SSLCertVerificationError as error:
            connection.close()
            raise CertificateError(_certificate_problem(error)) from None
        except OSError as error:
            connection.close()
            raise ControllerError(_reason(error)) from None
        except CertificateError:
            connection.close()
            raise
        with self._lock:
            self._http, self._socket = connection, connection.sock
        return found

    def request(
        self,
        method: str,
        path: str,
        body: object = None,
        *,
        headers: Mapping[str, str] | None = None,
        timeout: float,
        repeat: bool = True,
    ) -> object:
        """Send one request and return the JSON document in the answer.

        `repeat` must be False if the other side gives each answer only once.
        """
        if (method, path) not in self._allowed:
            raise ValueError("this request is not in the list of allowed ones")
        # The controller may close the connection after an answer, or later when nothing happens.
        # We may notice the latter only now, so such a request gets a second try.
        is_open = self._http is not None and self._http.sock is not None
        if not is_open:
            self.connect()
        try:
            return self._send(method, path, body, headers, timeout)
        except _Dropped:
            if not is_open or not repeat:
                raise
        self.connect()
        return self._send(method, path, body, headers, timeout)

    def _send(
        self,
        method: str,
        path: str,
        body: object,
        headers: Mapping[str, str] | None,
        timeout: float,
    ) -> object:
        data = None if body is None else json.dumps(body).encode()
        headers = {"Content-Type": "application/json", **(headers or {})}
        # The timeout of a socket starts again with each byte. This one is for everything.
        is_late = threading.Event()
        self._interrupted = False

        def give_up() -> None:
            is_late.set()
            self.interrupt()

        end = threading.Timer(timeout, give_up)
        end.daemon = True
        end.start()
        try:
            self._socket.settimeout(timeout)
            self._http.request(method, path, data, headers)
            with self._http.getresponse() as answer:
                content = answer.read(MAX_ANSWER + 1)
        except (OSError, http.client.HTTPException, ValueError) as error:
            self.close()
            if is_late.is_set():
                reason = "no answer in time"
            elif isinstance(error, ConnectionError | ssl.SSLEOFError) and not self._interrupted:
                raise _Dropped("it closed the connection") from None
            elif isinstance(error, OSError):
                reason = _reason(error)
            else:
                reason = "its answer is not valid"  # the text of the error could quote it
            raise ControllerError(reason) from None
        finally:
            end.cancel()
        if answer.status not in (200, 201):
            self.close()
            raise RequestRefused(answer.status)
        if len(content) > MAX_ANSWER:
            self.close()
            raise ControllerError("its answer is too large")
        try:
            return json.loads(content) if content.strip() else None
        except (ValueError, RecursionError):
            self.close()
            raise ControllerError("its answer is not valid") from None

    def interrupt(self) -> None:
        """Let a running request fail now. Another thread may call this."""
        with self._lock:
            self._interrupted = True
            if self._socket is None:
                return
            # Not the method of the encrypted socket: that one would also remove the encryption, and
            # the waiting thread could then take the rest of the data for an answer.
            with contextlib.suppress(OSError):  # it may be closed already
                socket.socket.shutdown(self._socket, socket.SHUT_RDWR)

    def close(self) -> None:
        with self._lock:
            if self._http is not None:
                self._http.close()
                self._http = self._socket = None


def _create_context(files: ClientFiles, root: Path) -> ssl.SSLContext:
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    context.check_hostname = False  # see the start of this file
    context.verify_mode = ssl.CERT_REQUIRED
    # Certificates must follow the standard exactly. Both published ones of Bosch do.
    context.verify_flags |= ssl.VERIFY_X509_STRICT
    context.load_verify_locations(root)
    (authority,) = context.get_ca_certs(binary_form=True)
    if root == ROOT and hashlib.sha256(authority).hexdigest() != ROOT_SHA256:
        raise SettingsError(f"{root.name} is not the certificate of Bosch")
    try:
        context.load_cert_chain(files.certificate, files.key)
    except OSError as error:
        reason = error.strerror or type(error).__name__
        raise SettingsError(f"cannot use our key and certificate for Bosch: {reason}") from None
    return context


def _controller_id(certificate: Mapping[str, object]) -> str:
    names = [
        value
        for part in certificate.get("subject", ())
        for name, value in part
        if name == "commonName"
    ]
    if len(names) != 1 or not _CONTROLLER_ID.fullmatch(names[0]):
        raise CertificateError("its certificate contains no ID of a controller")
    return names[0]


def _certificate_problem(error: ssl.SSLCertVerificationError) -> str:
    if error.verify_code in _STRICT_ERRORS:
        return (
            "its certificate does not follow the standard exactly, although this may be the right "
            f"controller ({error.verify_message}). Do not turn off the check. Report this text"
        )
    return f"its certificate is not accepted ({error.verify_message})"


def _reason(error: OSError) -> str:
    if isinstance(error, TimeoutError):
        return "no answer in time"
    if isinstance(error, ssl.SSLError):
        # For example TLSV1_ALERT_UNKNOWN_CA: it does not know our key.
        return f"no encrypted connection ({error.reason or type(error).__name__})"
    return error.strerror or type(error).__name__

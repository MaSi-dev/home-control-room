"""Invented controllers for the tests, also those that must not be trusted."""

import contextlib
import ssl
import threading
from socket import create_server

from home_control_room.collectors.bosch import pairing, simulator
from home_control_room.collectors.bosch.client import LONG_POLLING, POLL, Client
from home_control_room.collectors.bosch.settings import Settings, client_files
from home_control_room.collectors.bosch.simulator import CONTROLLER_ID, Certificates, Simulator

HOME = "127.0.0.1"
ROOMS = {"hz_1": "bedroom", "hz_2": "living_room", "hz_3": "bathroom"}


_EXTRA = (
    simulator.OPENSSL_SETTINGS
    + """
[sloppy]
basicConstraints = critical, CA:FALSE
keyUsage = critical, digitalSignature, keyCertSign
subjectKeyIdentifier = hash
authorityKeyIdentifier = keyid
[ca]
default_ca = issuing
[issuing]
certificate = issuing.crt
private_key = issuing.key
new_certs_dir = .
database = database
default_md = sha256
policy = names
preserve = yes
rand_serial = yes
[names]
organizationName = optional
commonName = optional
"""
)


class FaultySimulator(Simulator):
    """Gives the answers in `faults` instead of the right ones. Each is used once.

    With `loses_news`, the next news get lost on their way, together with the connection.
    """

    def __init__(self, *arguments, **options):
        super().__init__(*arguments, change_interval=None, **options)
        self.faults = {}  # path: list of (status, content)
        self.loses_news = False

    def answer(self, method, path, document):
        if self.faults.get(path):
            return self.faults[path].pop(0)
        status, content = super().answer(method, path, document)
        is_poll = path == LONG_POLLING and document[0]["method"] == POLL
        if self.loses_news and is_poll and content[0].get("result"):
            self.loses_news = False
            raise ConnectionError("simulated")
        return status, content


def register(controller, folder, root):
    """Pair with a simulator. Return the settings and the files of the client."""
    client = pairing.create_client(folder)
    files = client_files(folder, client)
    pairing.register(
        HOME,
        files,
        controller_id=CONTROLLER_ID,
        password=simulator.PASSWORD,
        port=controller.pairing_port,
        root=root,
    )
    return Settings(HOME, CONTROLLER_ID, client, ROOMS), files


def connect(controller, folder, root):
    settings, files = register(controller, folder, root)
    return Client(settings, files, port=controller.port, root=root)


def replace_controller(certificates, name, subject, *, kind="controller", dates=None):
    """Create another controller of the same authority. Return what it sends."""
    folder = certificates.root.parent
    simulator.openssl(
        folder, "req", "-new", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:prime256v1",
        "-nodes", "-keyout", f"{name}.key", "-subj", subject, "-config", "openssl.cnf",
        "-out", f"{name}.csr",
    )  # fmt: skip
    # Not `openssl x509`, because new versions refuse to create an expired certificate with it.
    (folder / "extra.cnf").write_text(_EXTRA)
    (folder / "database").write_text("")
    limits = ["-startdate", dates[0], "-enddate", dates[1]] if dates else ["-days", "365"]
    simulator.openssl(
        folder, "ca", "-batch", "-notext", "-config", "extra.cnf", *limits,
        "-extensions", kind, "-in", f"{name}.csr", "-out", f"{name}.crt",
    )  # fmt: skip
    chain = folder / f"{name}-chain.crt"
    chain.write_text((folder / f"{name}.crt").read_text() + (folder / "issuing.crt").read_text())
    return Certificates(certificates.root, chain, folder / f"{name}.key")


@contextlib.contextmanager
def raw_server(certificates, behaviour):
    """Accept encrypted connections and call `behaviour` with each of them and its number."""
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(certificates.chain, certificates.key)
    ended = threading.Event()

    def serve():
        number = 0
        while not ended.is_set():
            try:
                plain, _ = listener.accept()
            except OSError:
                return
            number += 1
            with contextlib.suppress(OSError), context.wrap_socket(plain, server_side=True) as wire:
                behaviour(wire, number)

    with create_server((HOME, 0)) as listener:
        listener.settimeout(20)
        threading.Thread(target=serve, daemon=True).start()
        yield listener.getsockname()[1]
        ended.set()

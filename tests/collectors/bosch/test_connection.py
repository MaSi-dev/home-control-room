"""Who is trusted, and what happens with wrong, huge and slow answers."""

import contextlib
import hashlib
import socket
import ssl
import threading
import time

import pytest
from support.bosch import HOME, raw_server, register, replace_controller

from home_control_room.collectors.bosch import connection as connection_module
from home_control_room.collectors.bosch import pairing, simulator
from home_control_room.collectors.bosch.connection import (
    ROOT,
    ROOT_SHA256,
    CertificateError,
    Connection,
    ControllerError,
    RequestRefused,
)
from home_control_room.collectors.bosch.settings import client_files
from home_control_room.collectors.bosch.simulator import CONTROLLER_ID, Certificates, Simulator
from home_control_room.mqtt import SettingsError

PATH = "/smarthome/rooms"
ANSWER = b"HTTP/1.1 200 OK\r\nContent-Length: 3\r\n\r\n[1]"


@pytest.fixture(scope="session")
def files(tmp_path_factory):
    folder = tmp_path_factory.mktemp("client")
    return client_files(folder, pairing.create_client(folder))


@pytest.fixture
def connect(files, certificates):
    """Return a function that prepares a connection, which trusts only the right authority."""
    opened = []

    def connect(port, controller_id=CONTROLLER_ID, root=certificates.root):
        opened.append(
            Connection(
                HOME, port, files, controller_id=controller_id, allowed={("GET", PATH)}, root=root
            )
        )
        return opened[-1]

    yield connect
    for connection in opened:
        connection.close()


def test_the_root_is_the_published_one_of_bosch():
    der = ssl.PEM_cert_to_DER_cert(ROOT.read_text())
    assert hashlib.sha256(der).hexdigest() == ROOT_SHA256
    assert ROOT_SHA256.startswith("cad747fb4825bd5b") and ROOT_SHA256.endswith("fe8bc1e335")


def test_a_changed_root_is_noticed(files, certificates, monkeypatch):
    monkeypatch.setattr(connection_module, "ROOT", certificates.root)
    with pytest.raises(SettingsError, match="not the certificate of Bosch"):
        Connection(HOME, 1, files, controller_id="x", allowed=(), root=certificates.root)


def test_only_bosch_is_trusted_and_every_check_is_on(files):
    context = connection_module._create_context(files, ROOT)
    assert context.verify_mode is ssl.CERT_REQUIRED
    assert context.verify_flags & ssl.VERIFY_X509_STRICT
    assert context.minimum_version is ssl.TLSVersion.TLSv1_2
    (authority,) = context.get_ca_certs()
    assert (("commonName", "Smart Home Controller Productive Root CA"),) in authority["subject"]


def test_the_right_controller_is_accepted(connect, controller):
    assert connect(controller.pairing_port).connect() == CONTROLLER_ID


def rejected(connect, certificates, **options):
    """Let a wrong controller answer. Return the error, after a check that it got no request."""
    with Simulator(certificates, change_interval=None) as wrong:
        # The server for the pairing asks for no certificate, so only our checks can fail.
        with pytest.raises(CertificateError) as error:
            connect(wrong.pairing_port, **options).request("GET", PATH, timeout=5)
        assert wrong.requests == []
    return str(error.value)


def test_a_controller_from_another_authority_is_rejected(connect, tmp_path):
    # Everything has the right name, but the keys are different.
    assert "not accepted" in rejected(connect, simulator.create_certificates(tmp_path))


def test_another_controller_of_the_same_authority_is_rejected(connect, certificates):
    other = replace_controller(certificates, "other", "/CN=00-00-5e-00-53-99")
    assert rejected(connect, other) == "this is not the controller that was paired"


def test_an_expired_certificate_is_rejected(connect, certificates):
    expired = replace_controller(
        certificates,
        "expired",
        f"/CN={CONTROLLER_ID}",
        dates=("200101000000Z", "200102000000Z"),
    )
    assert "expired" in rejected(connect, expired)


def test_a_certificate_that_signs_itself_is_rejected(connect, tmp_path):
    (tmp_path / "openssl.cnf").write_text(simulator.OPENSSL_SETTINGS)
    simulator.issue(tmp_path, "alone", CONTROLLER_ID, "controller", issuer=None)
    alone = Certificates(tmp_path / "x", tmp_path / "alone.crt", tmp_path / "alone.key")
    assert "signed certificate" in rejected(connect, alone)


def test_a_controller_without_the_certificate_in_between_is_rejected(connect, certificates):
    leaf = certificates.root.with_name("controller.crt")
    assert "not accepted" in rejected(
        connect, Certificates(certificates.root, leaf, certificates.key)
    )


@pytest.mark.parametrize("subject", ["/O=nobody", f"/CN={CONTROLLER_ID}/CN=second", "/CN=a b"])
def test_a_certificate_without_a_clear_id_is_rejected(connect, certificates, subject):
    unclear = replace_controller(certificates, "unclear", subject)
    assert "no ID" in rejected(connect, unclear, controller_id=None)


def test_a_certificate_that_breaks_a_strict_rule_gives_a_clear_error(connect, certificates):
    sloppy = replace_controller(certificates, "sloppy", f"/CN={CONTROLLER_ID}", kind="sloppy")
    message = rejected(connect, sloppy)
    assert "does not follow the standard exactly" in message
    assert "Do not turn off the check" in message


def test_somebody_in_between_is_noticed_before_anything_is_sent(connect, controller, tmp_path):
    """Like a proxy that opens the encryption and passes everything on to the real controller."""
    seen = []

    def forward(wire, number):
        with socket.create_connection((HOME, controller.pairing_port)):
            seen.append(wire.recv(1000))

    with (
        raw_server(simulator.create_certificates(tmp_path), forward) as port,
        pytest.raises(CertificateError),
    ):
        connect(port).request("GET", PATH, timeout=5)
    assert not any(seen)
    assert controller.requests == []


def test_the_check_is_repeated_for_every_connection(connect, controller, certificates):
    other = replace_controller(certificates, "later", "/CN=00-00-5e-00-53-98")
    with raw_server(certificates, lambda wire, _: (wire.recv(1000), wire.sendall(ANSWER))) as port:
        connection = connect(port)
        assert connection.request("GET", PATH, timeout=5) == [1]
    with Simulator(other, change_interval=None) as wrong:
        connection._port = wrong.pairing_port
        with pytest.raises(CertificateError):
            connection.request("GET", PATH, timeout=5)
        assert wrong.requests == []


def test_nobody_without_a_known_key_gets_an_answer(connect, controller):
    with pytest.raises(ControllerError):
        connect(controller.port).request("GET", PATH, timeout=5)
    assert controller.requests == []


@pytest.mark.parametrize(
    "request_", [("POST", PATH), ("GET", PATH + "/"), ("GET", PATH + "?a"), ("get", PATH)]
)
def test_what_is_not_in_the_list_is_refused_before_a_connection(connect, request_):
    with pytest.raises(ValueError, match="not in the list"):
        connect(1).request(*request_, timeout=5)


def test_a_connection_that_was_closed_while_idle_is_opened_again(connect, certificates):
    def answer_once(wire, number):
        wire.recv(1000)
        wire.sendall(ANSWER)

    with raw_server(certificates, answer_once) as port:
        connection = connect(port)
        for _ in range(3):
            assert connection.request("GET", PATH, timeout=5) == [1]


def test_a_new_connection_without_an_answer_is_not_tried_again(connect, certificates):
    numbers = []

    def hang_up(wire, number):
        numbers.append(number)
        wire.recv(1000)

    with (
        raw_server(certificates, hang_up) as port,
        pytest.raises(ControllerError, match="closed the connection"),
    ):
        connect(port).request("GET", PATH, timeout=5)
    assert numbers == [1]


@pytest.mark.parametrize(
    ("answer", "reason"),
    [
        (b"not HTTP\r\n\r\n", "not valid"),
        (b"HTTP/1.1 200 OK\r\nContent-Length: 9\r\n\r\nnot JSON!", "not valid"),
        (b"HTTP/1.1 200 OK\r\nContent-Length: 1\r\n\r\n\xff", "not valid"),
        (b"HTTP/1.1 200 OK\r\nContent-Length: 90\r\n\r\n[", "closed|not valid"),
        (b"HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\nzz\r\n", "not valid"),
    ],
)
def test_wrong_answers_are_an_error_that_quotes_nothing(connect, certificates, answer, reason):
    with (
        raw_server(certificates, lambda wire, _: (wire.recv(1000), wire.sendall(answer))) as port,
        pytest.raises(ControllerError, match=reason) as error,
    ):
        connect(port).request("GET", PATH, timeout=5)
    assert "JSON!" not in str(error.value) and "HTTP" not in str(error.value)


def test_deeply_nested_json_is_an_error(connect, certificates):
    body = b"[" * 200_000
    answer = b"HTTP/1.1 200 OK\r\nContent-Length: %d\r\n\r\n%s" % (len(body), body)
    with (
        raw_server(certificates, lambda wire, _: (wire.recv(1000), wire.sendall(answer))) as port,
        pytest.raises(ControllerError, match="not valid"),
    ):
        connect(port).request("GET", PATH, timeout=5)


def test_a_huge_answer_is_not_read_to_the_end(connect, certificates, monkeypatch):
    monkeypatch.setattr(connection_module, "MAX_ANSWER", 100_000)
    sent = []

    def flood(wire, number):
        wire.recv(1000)
        wire.sendall(b"HTTP/1.1 200 OK\r\n\r\n")
        while True:
            sent.append(wire.send(b" " * 10_000))

    with raw_server(certificates, flood) as port, pytest.raises(ControllerError, match="too large"):
        connect(port).request("GET", PATH, timeout=10)
    assert sum(sent) < 5_000_000


@pytest.mark.parametrize("start", [b"", b"HTTP/1.1 200 OK\r\n", b"HTTP/1.1 200 OK\r\n\r\n"])
def test_a_slow_answer_ends_in_time(connect, certificates, start):
    """Each byte would start the timeout of a socket again. The limit is for everything."""

    def drip(wire, number):
        wire.recv(1000)
        wire.sendall(start)
        while True:
            wire.sendall(b"a")
            time.sleep(0.05)

    begin = time.monotonic()
    with (
        raw_server(certificates, drip) as port,
        pytest.raises(ControllerError, match="no answer in time"),
    ):
        connect(port).request("GET", PATH, timeout=0.5)
    assert time.monotonic() - begin < 3


def test_somebody_who_never_answers_the_handshake(connect, monkeypatch):
    monkeypatch.setattr(connection_module, "CONNECT_TIMEOUT", 0.3)
    with (
        socket.create_server((HOME, 0)) as listener,
        pytest.raises(ControllerError, match="no answer in time"),
    ):
        connect(listener.getsockname()[1]).connect()


def test_interrupt_ends_a_waiting_request_without_a_second_try(connect, certificates):
    numbers = []

    def wait(wire, number):
        numbers.append(number)
        wire.recv(1000)
        with contextlib.suppress(OSError):
            wire.recv(1000)

    with raw_server(certificates, wait) as port:
        connection = connect(port)
        connection.connect()
        timer = threading.Timer(0.3, connection.interrupt)
        timer.start()
        begin = time.monotonic()
        with pytest.raises(ControllerError):
            connection.request("GET", PATH, timeout=20)
        assert time.monotonic() - begin < 3
    assert numbers == [1]


@pytest.mark.parametrize("status", [301, 400, 403, 500])
def test_an_error_or_a_redirect_is_not_followed(controller, tmp_path, certificates, status):
    settings, files = register(controller, tmp_path, certificates.root)
    controller.requests.clear()
    controller.faults[PATH] = [(status, {"private": "content"})]
    connection = Connection(
        HOME,
        controller.port,
        files,
        controller_id=settings.controller_id,
        allowed={("GET", PATH)},
        root=certificates.root,
    )
    with pytest.raises(RequestRefused, match=str(status)) as error:
        connection.request("GET", PATH, timeout=5)
    assert error.value.status == status
    assert "private" not in str(error.value)
    assert len(controller.requests) == 1


def test_a_missing_or_foreign_key_is_a_clear_error(files, tmp_path, certificates):
    missing = client_files(tmp_path, "oss_missing")
    with pytest.raises(SettingsError, match="our key"):
        Connection(HOME, 1, missing, controller_id="x", allowed=())
    other = client_files(tmp_path, pairing.create_client(tmp_path))
    mixed = type(files)(files.certificate, other.key)
    with pytest.raises(SettingsError, match="our key"):
        Connection(HOME, 1, mixed, controller_id="x", allowed=())

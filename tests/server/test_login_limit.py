import threading
from concurrent.futures import ThreadPoolExecutor

import argon2
import pytest
from psycopg_pool import ConnectionPool

from home_control_room.server import known_devices, login, login_limit
from home_control_room.server.errors import Refused
from home_control_room.server.login_limit import Client
from home_control_room.server.passwords import Passwords


@pytest.fixture
def open_pool(pool: ConnectionPool):
    pool.open(wait=True)
    return pool


DEVICE, OTHER_DEVICE = b"1" * 32, b"2" * 32


def attempts(app, count, username="alex", address="192.0.2.1", device=None):
    """Return how many of the attempts were allowed."""
    allowed = 0
    for number in range(count):
        client = Client(username.format(number), address.format(number), device)
        try:
            login_limit.count(app, client)
            allowed += 1
        except Refused as error:
            assert error.code == "too_many_attempts"
    return allowed


def let_time_pass(owner, time):
    owner.execute("UPDATE login_attempts SET attempted_at = attempted_at - %s::interval", [time])


def test_the_three_limits(app, owner):
    assert attempts(app, 7) == 5
    assert attempts(app, 7, username="sam") == 5  # another user
    assert attempts(app, 7, address="192.0.2.2") == 5  # another address
    assert attempts(app, 20, username="user{}") == 10  # 20 for the address, 10 are used
    assert attempts(app, 60, address="198.51.100.{}") == 40  # 50 for the user, 10 are used
    let_time_pass(owner, "15 minutes")
    assert attempts(app, 7) == 5


@pytest.mark.parametrize("others", [{}, {"address": "198.51.100.{}"}, {"username": "user{}"}])
def test_nobody_blocks_a_known_device(app, others):
    attempts(app, 70, **others)
    attempts(app, 70, device=OTHER_DEVICE)
    attempts(app, 70, device=DEVICE, username="sam")  # another user of the same browser
    assert attempts(app, 12, device=DEVICE) == 10
    # Its own address does not matter either.
    assert attempts(app, 1, device=DEVICE, address="203.0.113.7") == 0


def test_a_known_device_blocks_nobody_else(app, owner):
    for number in range(8):
        assert attempts(app, 12, device=bytes([number]) * 32) == 10
    assert attempts(app, 7) == 5
    assert attempts(app, 20, username="user{}") == 15
    let_time_pass(owner, "15 minutes")
    assert attempts(app, 1, device=bytes(32)) == 1


def test_a_check_counts_nothing(app, owner):
    for client in (Client("alex", "192.0.2.1"), Client("alex", "192.0.2.1", DEVICE)):
        for _ in range(30):
            login_limit.check(app, client)
        attempts(app, 10, device=client.device)
        with pytest.raises(Refused) as error:
            login_limit.check(app, client)
        assert error.value.code == "too_many_attempts"
        assert 890 <= error.value.retry_after <= 900


def test_retry_after_is_the_time_until_the_next_try(app, owner):
    attempts(app, 1)
    let_time_pass(owner, "10 minutes")
    attempts(app, 4)
    with pytest.raises(Refused) as error:
        login_limit.count(app, Client("alex", "192.0.2.1"))
    assert 290 <= error.value.retry_after <= 300
    let_time_pass(owner, f"{error.value.retry_after} seconds")
    assert attempts(app, 2) == 1  # only the oldest one no longer counts


def test_refused_attempts_do_not_make_it_longer(app, owner):
    attempts(app, 5)
    let_time_pass(owner, "14 minutes 58 seconds")
    assert attempts(app, 20) == 0
    let_time_pass(owner, "2 seconds")
    assert attempts(app, 1) == 1


def test_the_clock_is_set_back(open_pool, add_user, passwords, owner):
    """Attempts from the future must not lock anyone until that time comes again."""
    add_user("alex", "admin")

    def log_in(password):
        return login.log_in(
            open_pool, passwords, username="alex", password=password,
            address="192.0.2.1", device_token=None,
        )  # fmt: skip

    def guess(count):
        for _ in range(count):
            with pytest.raises(Refused) as error:
                log_in("invented wrong")
        return error.value.code

    assert guess(6) == "too_many_attempts"
    let_time_pass(owner, "-3 days")
    assert log_in("invented alex word").user.username == "alex"
    # From now on, the limit works as always.
    assert guess(5) == "wrong_login"
    assert guess(1) == "too_many_attempts"
    let_time_pass(owner, "15 minutes")
    log_in("invented alex word")


@pytest.mark.parametrize(
    ("first", "second"),
    [
        ("192.0.2.1", "::ffff:192.0.2.1"),
        ("2001:db8::1", "2001:DB8:0::1"),
        ("fe80::1%eth0", "fe80::1%eth1"),
        ("2001:db8:0:1::1", "2001:db8:0:1:ffff:ffff:ffff:ffff"),  # one home
        ("", "testclient"),
    ],
)
def test_the_same_address_in_another_form(app, first, second):
    assert attempts(app, 3, address=first) + attempts(app, 3, address=second) == 5


@pytest.mark.parametrize(
    ("first", "second"),
    [("192.0.2.1", "192.0.2.2"), ("2001:db8:0:1::1", "2001:db8:0:2::1")],
)
def test_different_addresses(app, first, second):
    assert attempts(app, 6, address=first) + attempts(app, 6, address=second) == 10


def test_old_attempts_are_deleted(app, owner):
    attempts(app, 3)
    let_time_pass(owner, "15 minutes")
    attempts(app, 1)
    login_limit.delete_old(app)
    assert owner.execute("SELECT count(*) FROM login_attempts").fetchone() == (1,)
    let_time_pass(owner, "-3 days")
    login_limit.delete_old(app)
    assert owner.execute("SELECT count(*) FROM login_attempts").fetchone() == (0,)


def test_user_names_are_only_stored_as_a_hash(app, owner):
    attempts(app, 1, username="invented password in the wrong field")
    ((row,),) = owner.execute("SELECT a::text FROM login_attempts a").fetchall()
    assert "invented" not in row
    assert b"invented".hex() not in row


def when_there_is_a_place(work):
    """Do it again as long as too many others are waiting."""
    while True:
        try:
            return work()
        except Refused as error:
            if error.code != "unavailable":
                raise


@pytest.mark.parametrize(("is_known", "limit"), [(False, 5), (True, 10)])
def test_many_attempts_at_the_same_time_get_no_more_tries(
    open_pool, add_user, passwords, app, is_known, limit
):
    alex = add_user("alex", "admin")
    token = known_devices.remember(app, alex.id, None) if is_known else None
    checked = []
    real = passwords._hasher.verify
    passwords._hasher.verify = lambda *arguments: checked.append(1) or real(*arguments)
    barrier = threading.Barrier(20)

    def guess(number):
        barrier.wait()
        with pytest.raises(Refused) as error:
            when_there_is_a_place(
                lambda: login.log_in(
                    open_pool, passwords, username="alex", password=f"invented {number}",
                    address="192.0.2.1", device_token=token,
                )
            )  # fmt: skip
        return error.value.code

    try:
        with ThreadPoolExecutor(20) as threads:
            codes = list(threads.map(guess, range(20)))
    finally:
        del passwords._hasher.verify
    assert sorted(codes) == ["too_many_attempts"] * (20 - limit) + ["wrong_login"] * limit
    assert len(checked) == limit  # counted before the expensive check
    # Without the queue in front of the passwords, only the database can stop them.
    with ThreadPoolExecutor(10) as threads:
        device = DEVICE if is_known else None
        results = list(
            threads.map(lambda n: count_directly(open_pool, "192.0.2.9", device), range(30))
        )
    assert results.count(True) == limit


def count_directly(pool, address, device=None):
    try:
        with pool.connection() as connection:
            login_limit.count(connection, Client("sam", address, device))
    except Refused:
        return False
    return True


def test_right_logins_never_count(open_pool, add_user, passwords, owner):
    """Many devices behind the same address can log in at the same time."""
    add_user("alex", "admin")

    def log_in(_):
        when_there_is_a_place(
            lambda: login.log_in(
                open_pool, passwords, username="alex", password="invented alex word",
                address="192.0.2.1", device_token=None,
            )
        )  # fmt: skip

    with ThreadPoolExecutor(8) as threads:
        list(threads.map(log_in, range(24)))
    assert owner.execute("SELECT count(*) FROM login_attempts").fetchone() == (0,)
    assert owner.execute("SELECT count(*) FROM sessions").fetchone() == (24,)


def test_login_renews_a_hash_with_old_parameters(open_pool, add_user, passwords, owner):
    add_user("alex", "admin")
    before = owner.execute("SELECT password_hash, password_changed_at FROM users").fetchone()
    stronger = Passwords(argon2.PasswordHasher(time_cost=2, memory_cost=8, parallelism=1))
    options = {"username": "alex", "address": "192.0.2.1", "device_token": None}
    with pytest.raises(Refused):
        login.log_in(open_pool, stronger, password="invented wrong", **options)
    after = owner.execute("SELECT password_hash, password_changed_at FROM users").fetchone()
    assert after == before
    for _ in range(2):
        login.log_in(open_pool, stronger, password="invented alex word", **options)
    after = owner.execute("SELECT password_hash, password_changed_at FROM users").fetchone()
    assert "t=2" in after[0]
    assert after[1] == before[1]

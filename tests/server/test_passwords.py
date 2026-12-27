import threading

import argon2
import pytest

from home_control_room.server import passwords as module
from home_control_room.server.errors import Refused
from home_control_room.server.passwords import Passwords


def test_real_parameters_are_better_than_the_minimum_of_owasp():
    with Passwords().slot() as hasher:
        stored = hasher.hash("invented words")
        assert hasher.verify("invented words", stored)
    parameters = argon2.extract_parameters(stored)
    assert parameters.type is argon2.Type.ID
    assert parameters.memory_cost >= 19 * 1024
    assert parameters.time_cost >= 2
    assert (parameters.salt_len, parameters.hash_len) == (16, 32)
    # All checks at the same time fit into the memory limit of the container in compose.yaml.
    assert module.PARALLEL * module.MEMORY <= 160 * 1024


def test_verify(passwords):
    with passwords.slot() as hasher:
        stored = hasher.hash("invented words")
        assert stored != hasher.hash("invented words")  # another salt
        assert hasher.verify("invented words", stored)
        assert not hasher.verify("invented wordz", stored)
        assert not hasher.verify("invented words", None)
        assert not hasher.verify("invented words", "damaged")


def test_unknown_users_cost_the_same_work(passwords, monkeypatch):
    with passwords.slot() as hasher:
        stored = hasher.hash("invented words")
        checked = []
        real = hasher._argon.verify

        class Recorder:
            def verify(self, one, password):
                checked.append(argon2.extract_parameters(one))
                return real(one, password)

        monkeypatch.setattr(hasher, "_argon", Recorder())
        hasher.verify("x", stored)
        hasher.verify("x", None)
    assert len(checked) == 2
    assert checked[0] == checked[1]


def test_old_parameters_are_outdated(passwords):
    with passwords.slot() as hasher:
        stored = hasher.hash("invented words")
        assert not hasher.is_outdated(stored)
    stronger = argon2.PasswordHasher(time_cost=2, memory_cost=8, parallelism=1)
    with Passwords(stronger).slot() as hasher:
        assert hasher.is_outdated(stored)
        assert hasher.verify("invented words", stored)


def test_only_a_few_at_the_same_time_and_a_short_queue():
    cheap = argon2.PasswordHasher(time_cost=1, memory_cost=8, parallelism=1)
    passwords = Passwords(cheap, parallel=2, waiting=3)
    lock, go_on = threading.Lock(), threading.Event()
    running = highest = refused = 0

    def work():
        nonlocal running, highest, refused
        try:
            with passwords.slot():
                with lock:
                    running += 1
                    highest = max(highest, running)
                go_on.wait(5)
                with lock:
                    running -= 1
        except Refused as error:
            assert error.code == "unavailable"
            with lock:
                refused += 1

    threads = [threading.Thread(target=work) for _ in range(12)]
    for thread in threads:
        thread.start()
    while sum(thread.is_alive() for thread in threads) > 5:  # the others were refused at once
        pass
    assert (running, refused) == (2, 7)
    go_on.set()
    for thread in threads:
        thread.join()
    assert highest == 2
    assert not passwords._taken  # all places are free again
    for _ in range(6):  # also after an error
        with pytest.raises(ZeroDivisionError), passwords.slot():
            raise ZeroDivisionError


def test_one_client_cannot_take_all_places(passwords):
    def enter(**limits):
        slot = passwords.slot(limits)
        slot.__enter__()
        return slot

    first = enter(address=1, everyone=2)
    # Refused at once, although nobody uses the second place for a check.
    with pytest.raises(Refused, match="Too many logins"):
        enter(address=1, everyone=2)
    second = enter(other_address=1, everyone=2)
    first.__exit__(None, None, None)
    # A refused request takes no place, also not under its other keys.
    third = enter(address=1, everyone=2)
    with pytest.raises(Refused, match="Too many logins"):
        enter(new_address=1, everyone=2)
    second.__exit__(None, None, None)
    third.__exit__(None, None, None)
    with passwords.slot({"new_address": 1}):
        pass
    assert not passwords._taken  # nothing is left in the memory

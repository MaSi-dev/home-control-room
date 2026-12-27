"""Hash and check passwords with Argon2id, without using up the memory of the Pi."""

import secrets
import threading
from collections import Counter
from collections.abc import Hashable, Iterator, Mapping
from contextlib import contextmanager

import argon2

from home_control_room.server.errors import Refused

MIN_LENGTH = 12
MAX_LENGTH = 128

# More than OWASP asks for (19 MiB and 2 rounds). Less than half a second on a Pi 5.
MEMORY = 64 * 1024  # KiB for each password that is being checked
ROUNDS = 3
PARALLEL = 2  # passwords at the same time, so 128 MiB at most
WAITING = 12  # requests that may wait for that. All others are refused at once


class Hasher:
    """Only available inside of `Passwords.slot`, so that the limit cannot be forgotten."""

    def __init__(self, argon: argon2.PasswordHasher) -> None:
        self._argon = argon
        self._dummy = argon.hash(secrets.token_hex())

    def hash(self, password: str) -> str:
        return self._argon.hash(password)

    def verify(self, password: str, stored: str | None) -> bool:
        """Compare with a stored hash. Without one, do the same work and return False."""
        try:
            self._argon.verify(stored or self._dummy, password)
        except (argon2.exceptions.VerificationError, argon2.exceptions.InvalidHashError):
            return False
        return stored is not None

    def is_outdated(self, stored: str) -> bool:
        """Return whether the hash was made with other parameters than today's."""
        return self._argon.check_needs_rehash(stored)


class Passwords:
    def __init__(
        self,
        argon: argon2.PasswordHasher | None = None,
        *,
        parallel: int = PARALLEL,
        waiting: int = WAITING,
    ) -> None:
        self._hasher = Hasher(
            argon or argon2.PasswordHasher(time_cost=ROUNDS, memory_cost=MEMORY, parallelism=1)
        )
        self._running = threading.BoundedSemaphore(parallel)
        self._total = parallel + waiting
        self._lock = threading.Lock()
        self._taken = Counter()  # places by key. The key None counts all of them

    @contextmanager
    def slot(self, limits: Mapping[Hashable, int] | None = None) -> Iterator[Hasher]:
        """Wait until it is this request's turn. Refuse it if too many are waiting already.

        `limits` has the highest number of requests with the same key, for example an address. So
        one client cannot take all places.
        """
        limits = {None: self._total, **(limits or {})}
        with self._lock:
            if any(self._taken[key] >= limit for key, limit in limits.items()):
                raise Refused("unavailable", "Too many logins at the same time.", retry_after=5)
            self._taken.update(limits.keys())
        try:
            with self._running:
                yield self._hasher
        finally:
            with self._lock:
                self._taken.subtract(limits.keys())
                self._taken += Counter()  # removes the keys that are at zero

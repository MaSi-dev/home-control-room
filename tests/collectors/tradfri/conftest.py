import sys
from pathlib import Path

import pytest
from support.tradfri import FaultyGateway

from home_control_room.collectors.tradfri import openssl


@pytest.fixture
def library():
    """Tests with encryption need OpenSSL 3. Only on a Mac it may be missing. On Linux, as in CI
    and on the Pi, these tests then fail and are not skipped.
    """
    if sys.platform == "darwin" and not Path(openssl.NAME.format("ssl")).exists():
        pytest.skip("this Mac has no OpenSSL 3 from Homebrew")
    return openssl.load()


@pytest.fixture
def gateway(library):
    """An invented gateway. Its state changes only when the test wants it."""
    with FaultyGateway() as gateway:
        yield gateway

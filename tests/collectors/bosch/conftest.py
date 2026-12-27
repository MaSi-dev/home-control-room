import pytest
from support.bosch import FaultySimulator

from home_control_room.collectors.bosch import simulator


@pytest.fixture(scope="session")
def certificates(tmp_path_factory):
    """The certificates of the right controller."""
    return simulator.create_certificates(tmp_path_factory.mktemp("controller"))


@pytest.fixture
def controller(certificates):
    """An invented controller. Its answers can be replaced, and its values change on request."""
    with FaultySimulator(certificates, max_wait=0.1) as controller:
        yield controller

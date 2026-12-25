import pytest
from support.fake_broker import FakeBroker


@pytest.fixture
def broker():
    """A small MQTT broker that is already running."""
    broker = FakeBroker()
    broker.start()
    yield broker
    broker.close()


@pytest.fixture(autouse=True)
def no_real_broker(monkeypatch):
    """Tests must never talk to a broker that is set up on this computer."""
    for name in ("SOCKET", "HOST", "USERNAME", "PASSWORD_FILE"):
        monkeypatch.delenv(f"HCR_MQTT_{name}", raising=False)

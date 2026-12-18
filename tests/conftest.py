import pytest

from harness.deploy import registry
from harness.traffic import idempotency


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.fixture(autouse=True)
def isolated_state(tmp_path, monkeypatch):
    """Each test gets its own store, registry and deliveries/ folder."""
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)  # tests never call a paid model
    monkeypatch.setattr("harness.factory.stages.GATE_MAX_S", 3)  # never wait 40 min in a test
    monkeypatch.setattr("harness.factory.stages.GATE_POLL_S", 0.05)
    idempotency.use_store(idempotency.Store(str(tmp_path / "state.db")))
    registry.reset()
    yield
    registry.reset()

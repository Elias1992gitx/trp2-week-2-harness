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
    idempotency.use_store(idempotency.Store(str(tmp_path / "state.db")))
    registry.reset()
    yield
    registry.reset()

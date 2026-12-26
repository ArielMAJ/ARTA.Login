import pytest
from httpx import ASGITransport, AsyncClient

from src.configs.envs import Config
from src.app import get_app, lifespan
from src.utils import rate_limits


# All the tests are one address, in less than a minute
rate_limits.REQUESTS.times = 100_000
# And ask for many emails. The ones about the wait turn it on
Config.EMAIL_WAIT_SECONDS = 0


@pytest.fixture(scope="session")
def anyio_backend():
    """This fixture sets up asyncio as the async backend."""
    return "asyncio"


@pytest.fixture(scope="session")
async def app():
    """One for all the tests, as each app connects to the database by itself."""
    return get_app()


@pytest.fixture(scope="function")
async def client(app):
    async with lifespan(app):
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test"
        ) as client:
            yield client

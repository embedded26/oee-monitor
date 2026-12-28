import os

import pytest
from fastapi.testclient import TestClient

# CI sets TEST_DATABASE_URL to run the suite on PostgreSQL. The tests drop all tables, so
# they never use DATABASE_URL from the caller's environment.
os.environ["DATABASE_URL"] = os.environ.get("TEST_DATABASE_URL", "sqlite:///./test.db")
os.environ["API_KEY"] = "test-key-123456"

from oee_monitor.config import get_settings  # noqa: E402
from oee_monitor.db import models  # noqa: E402,F401
from oee_monitor.db.base import Base  # noqa: E402
from oee_monitor.db.session import get_engine, reset_engine, session_factory  # noqa: E402

API_KEY = "test-key-123456"


@pytest.fixture(autouse=True)
def fresh_db():
    get_settings.cache_clear()
    reset_engine()
    engine = get_engine()
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    yield
    Base.metadata.drop_all(engine)
    reset_engine()
    if os.path.exists("test.db"):
        os.remove("test.db")


@pytest.fixture
def db():
    with session_factory()() as session:
        yield session


@pytest.fixture
def client():
    from oee_monitor.main import create_app

    with TestClient(create_app()) as c:
        c.headers.update({"X-API-Key": API_KEY})
        yield c

import pytest
from pydantic import ValidationError

from oee_monitor.config import Settings


@pytest.mark.parametrize(
    "key", [None, "", "short", "dev-insecure-key", "change-me-to-a-long-random-value"]
)
def test_refuses_missing_or_placeholder_api_key(monkeypatch, key):
    if key is None:
        monkeypatch.delenv("API_KEY", raising=False)
    else:
        monkeypatch.setenv("API_KEY", key)
    with pytest.raises(ValidationError, match="set API_KEY"):
        Settings(_env_file=None)


def test_accepts_a_real_key(monkeypatch):
    monkeypatch.setenv("API_KEY", "0123456789abcdef0123456789abcdef")
    assert Settings(_env_file=None).api_key == "0123456789abcdef0123456789abcdef"

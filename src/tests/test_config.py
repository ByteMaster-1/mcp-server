import pytest
from pydantic import ValidationError

from mcp_server.config import Settings

# Every test builds its own Settings, passing `_env_file` explicitly, so a real .env
# on your machine can't change the results. monkeypatch.setenv / delenv change the
# environment for one test only; pytest puts everything back afterwards.

FIELDS = ["tool_timeout", "host", "sse_port", "streamable_port", "sse_ping_seconds", "keepalive_seconds"]


@pytest.fixture(autouse=True)
def clean_environment(monkeypatch):
    """Remove any MCP_* variables set in the terminal running the tests."""
    for field in FIELDS:
        monkeypatch.delenv(f"MCP_{field.upper()}", raising=False)


def test_defaults_without_env_or_file():
    s = Settings(_env_file=None)
    assert s.tool_timeout == 30.0
    assert s.host == "127.0.0.1"
    assert (s.sse_port, s.streamable_port) == (8000, 8001)
    assert (s.sse_ping_seconds, s.keepalive_seconds) == (15.0, 15.0)
    assert s.max_concurrent_tools == 8


def test_environment_variable_overrides_default(monkeypatch):
    monkeypatch.setenv("MCP_TOOL_TIMEOUT", "60")  # always text: Settings converts it
    monkeypatch.setenv("MCP_SSE_PORT", "9000")
    s = Settings(_env_file=None)
    assert s.tool_timeout == 60.0
    assert s.sse_port == 9000


def test_env_file_overrides_default(tmp_path):
    env_file = tmp_path / ".env"
    env_file.write_text("MCP_TOOL_TIMEOUT=45\nMCP_HOST=0.0.0.0\nSOME_OTHER_APP=ignored\n")
    s = Settings(_env_file=env_file)
    assert s.tool_timeout == 45.0
    assert s.host == "0.0.0.0"


def test_environment_variable_beats_env_file(monkeypatch, tmp_path):
    env_file = tmp_path / ".env"
    env_file.write_text("MCP_TOOL_TIMEOUT=45\n")
    monkeypatch.setenv("MCP_TOOL_TIMEOUT", "90")
    assert Settings(_env_file=env_file).tool_timeout == 90.0


def test_missing_env_file_is_fine(tmp_path):
    assert Settings(_env_file=tmp_path / "does-not-exist.env").tool_timeout == 30.0


@pytest.mark.parametrize(
    "name, raw",
    [
        ("MCP_TOOL_TIMEOUT", "abc"),
        ("MCP_TOOL_TIMEOUT", "0"),
        ("MCP_TOOL_TIMEOUT", "-5"),
        ("MCP_TOOL_TIMEOUT", "nan"),
        ("MCP_TOOL_TIMEOUT", "inf"),
        ("MCP_SSE_PORT", "abc"),
        ("MCP_SSE_PORT", "0"),
        ("MCP_SSE_PORT", "65536"),
        ("MCP_STREAMABLE_PORT", "80.5"),
        ("MCP_KEEPALIVE_SECONDS", "-1"),
        ("MCP_MAX_CONCURRENT_TOOLS", "0"),
        ("MCP_MAX_CONCURRENT_TOOLS", "2.5"),
    ],
)
def test_bad_values_are_rejected(monkeypatch, name, raw):
    monkeypatch.setenv(name, raw)
    field = name.removeprefix("MCP_").lower()
    with pytest.raises(ValidationError, match=field):  # the error names the setting
        Settings(_env_file=None)

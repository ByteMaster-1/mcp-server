import pytest

from mcp_server.config import ConfigError, _env_float, _env_port, _env_str

# monkeypatch.setenv / delenv change the environment for one test only;
# pytest puts everything back afterwards, so tests can't affect each other.


@pytest.mark.parametrize("helper, default", [(_env_float, 30.0), (_env_port, 8000), (_env_str, "127.0.0.1")])
@pytest.mark.parametrize("unset", ["missing", "empty"])
def test_unset_variable_uses_default(monkeypatch, helper, default, unset):
    if unset == "missing":
        monkeypatch.delenv("MCP_TEST_SETTING", raising=False)
    else:
        monkeypatch.setenv("MCP_TEST_SETTING", "  ")
    assert helper("MCP_TEST_SETTING", default) == default


@pytest.mark.parametrize("raw, expected", [("60", 60.0), ("0.5", 0.5), (" 2 ", 2.0)])
def test_env_float_converts_text(monkeypatch, raw, expected):
    monkeypatch.setenv("MCP_TEST_SETTING", raw)
    assert _env_float("MCP_TEST_SETTING", 30.0) == expected


@pytest.mark.parametrize("raw", ["abc", "0", "-5", "nan", "inf"])
def test_env_float_rejects_bad_values(monkeypatch, raw):
    monkeypatch.setenv("MCP_TEST_SETTING", raw)
    with pytest.raises(ConfigError, match="MCP_TEST_SETTING"):  # the message names the variable
        _env_float("MCP_TEST_SETTING", 30.0)


def test_env_port_converts_text(monkeypatch):
    monkeypatch.setenv("MCP_TEST_SETTING", "9000")
    assert _env_port("MCP_TEST_SETTING", 8000) == 9000


@pytest.mark.parametrize("raw", ["abc", "80.5", "0", "65536", "-1"])
def test_env_port_rejects_bad_values(monkeypatch, raw):
    monkeypatch.setenv("MCP_TEST_SETTING", raw)
    with pytest.raises(ConfigError, match="MCP_TEST_SETTING"):
        _env_port("MCP_TEST_SETTING", 8000)


def test_env_str_strips_whitespace(monkeypatch):
    monkeypatch.setenv("MCP_TEST_SETTING", " 0.0.0.0 ")
    assert _env_str("MCP_TEST_SETTING", "127.0.0.1") == "0.0.0.0"

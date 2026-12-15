"""Server settings: choices we made, safe to change.

Each setting has a default here and can be overridden with an environment
variable, e.g. `MCP_TOOL_TIMEOUT=60`. Values are read once, when this module is
first imported, so restart the server after changing one.

This module imports nothing from the package, so anything can import from it.
"""

import math
import os


class ConfigError(ValueError):
    """An environment variable holds a value we can't use."""


def _env_float(name: str, default: float) -> float:
    """A positive number from the environment, or `default` if the variable isn't set."""
    raw = os.environ.get(name)
    if raw is None or raw.strip() == "":
        return default
    try:
        value = float(raw)  # environment variables are always text: convert it
    except ValueError:
        raise ConfigError(f"{name} must be a number, got {raw!r}") from None
    # float() also accepts "inf" and "nan", so check the value is a real, positive number
    if not (math.isfinite(value) and value > 0):
        raise ConfigError(f"{name} must be a finite number greater than 0, got {raw!r}")
    return value


def _env_port(name: str, default: int) -> int:
    """A TCP port (1-65535) from the environment, or `default` if the variable isn't set."""
    raw = os.environ.get(name)
    if raw is None or raw.strip() == "":
        return default
    try:
        value = int(raw)
    except ValueError:
        raise ConfigError(f"{name} must be a whole number, got {raw!r}") from None
    if not 1 <= value <= 65535:
        raise ConfigError(f"{name} must be a port between 1 and 65535, got {raw!r}")
    return value


def _env_str(name: str, default: str) -> str:
    """Text from the environment, or `default` if the variable isn't set."""
    raw = os.environ.get(name)
    if raw is None or raw.strip() == "":
        return default
    return raw.strip()


# Who we are, sent to clients in `initialize` and `server/discover`. Not configurable:
# it's the server's identity, not a deployment choice.
SERVER_INFO = {"name": "my-mcp-server", "version": "1.0.0"}

# --- Tools ---
# seconds a tool may run before we answer with an error
DEFAULT_TOOL_TIMEOUT = _env_float("MCP_TOOL_TIMEOUT", 30.0)

# --- Network ---
# Local only by default. Changing this alone doesn't expose the server:
# transports/security.py still rejects requests whose Host header isn't local.
HOST = _env_str("MCP_HOST", "127.0.0.1")
SSE_PORT = _env_port("MCP_SSE_PORT", 8000)
STREAMABLE_PORT = _env_port("MCP_STREAMABLE_PORT", 8001)  # different, so both can run side by side

# --- Keep-alives (stop firewalls closing quiet connections) ---
SSE_PING_SECONDS = _env_float("MCP_SSE_PING_SECONDS", 15.0)  # idle SSE stream: send a ping this often
KEEPALIVE_SECONDS = _env_float("MCP_KEEPALIVE_SECONDS", 15.0)  # slow Streamable response: send a space this often

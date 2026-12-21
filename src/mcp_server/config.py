"""Server settings: choices we made, safe to change.

Every setting has its default below. Override one with an environment variable
(`MCP_` + the field name in capitals, e.g. `MCP_TOOL_TIMEOUT=60`) or a line in a
`.env` file at the repo root (see `.env.example`). A real environment variable
wins over `.env`. Values are read once, when this module is first imported, so
restart the server after changing one. A bad value stops the server at startup
with a message naming the setting.

This module imports nothing from the package, so anything can import from it.
"""

from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

# src/mcp_server/config.py -> parents[2] is the repo root. An absolute path, so the
# .env is found whichever folder you start the server from (e.g. `cd src`).
ENV_FILE = Path(__file__).resolve().parents[2] / ".env"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="MCP_",  # tool_timeout is read from MCP_TOOL_TIMEOUT
        env_file=ENV_FILE,  # optional: a missing file is simply skipped
        extra="ignore",  # other lines in .env (for other programs) aren't our business
    )

    # --- Tools ---
    tool_timeout: float = Field(30.0, gt=0, allow_inf_nan=False)  # seconds before a tool call errors

    # --- Network ---
    # Local only by default. Changing it alone doesn't expose the server:
    # transports/security.py still rejects requests whose Host header isn't local.
    host: str = "127.0.0.1"
    sse_port: int = Field(8000, ge=1, le=65535)
    streamable_port: int = Field(8001, ge=1, le=65535)  # different, so both can run side by side

    # --- Keep-alives (stop firewalls closing quiet connections) ---
    sse_ping_seconds: float = Field(15.0, gt=0, allow_inf_nan=False)  # idle SSE stream: ping this often
    keepalive_seconds: float = Field(15.0, gt=0, allow_inf_nan=False)  # slow Streamable reply: space this often

    # --- Concurrency ---
    max_concurrent_tools: int = Field(8, ge=1)  # tools running at once, server-wide; more get "busy"


settings = Settings()

# Who we are, sent to clients in `initialize` and `server/discover`. Not a setting:
# it's the server's identity, not a deployment choice.
SERVER_INFO = {"name": "my-mcp-server", "version": "1.0.0"}

# The names the rest of the code already imports, so core and transports don't change
DEFAULT_TOOL_TIMEOUT = settings.tool_timeout
HOST = settings.host
SSE_PORT = settings.sse_port
STREAMABLE_PORT = settings.streamable_port
SSE_PING_SECONDS = settings.sse_ping_seconds
KEEPALIVE_SECONDS = settings.keepalive_seconds
MAX_CONCURRENT_TOOLS = settings.max_concurrent_tools

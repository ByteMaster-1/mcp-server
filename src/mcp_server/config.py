"""Server settings: choices we made, safe to change.

This module imports nothing from the package, so anything can import from it.
(Next step: let environment variables override these.)
"""

# Who we are, sent to clients in `initialize` and `server/discover`
SERVER_INFO = {"name": "my-mcp-server", "version": "1.0.0"}

# --- Tools ---
DEFAULT_TOOL_TIMEOUT = 30.0  # seconds a tool may run before we answer with an error

# --- Network ---
HOST = "127.0.0.1"  # local only; see transports/security.py
SSE_PORT = 8000
STREAMABLE_PORT = 8001  # different port, so both transports can run side by side

# --- Keep-alives (stop firewalls closing quiet connections) ---
SSE_PING_SECONDS = 15.0  # idle SSE stream: send a ping comment this often
KEEPALIVE_SECONDS = 15.0  # slow Streamable response: send a space this often

"""Facts defined by the MCP and JSON-RPC specs.

These are not settings: changing a value here breaks compatibility with clients.
This module imports nothing from the package, so anything can import from it.
"""

# --- Protocol versions ---
# Handshake era: the client must call `initialize` first, and the version agreed
# there holds for the whole session.
HANDSHAKE_VERSIONS = ["2024-11-05", "2025-03-26", "2025-06-18", "2025-11-25"]
# Stateless era (2026-07-28): no handshake. Every request carries its own protocol
# version and client capabilities in `params._meta`, and `server/discover`
# replaces `initialize` for asking what the server supports.
STATELESS_VERSIONS = ["2026-07-28"]

# Our own labels for the two eras (stored on each Session)
HANDSHAKE = "handshake"
STATELESS = "stateless"

# Reserved `_meta` keys used by the 2026-07-28 per-request envelope
PROTOCOL_VERSION_KEY = "io.modelcontextprotocol/protocolVersion"
CLIENT_CAPABILITIES_KEY = "io.modelcontextprotocol/clientCapabilities"
SERVER_INFO_KEY = "io.modelcontextprotocol/serverInfo"

# Which methods exist in which era
HANDSHAKE_METHODS = {"initialize", "ping", "tools/list", "tools/call"}
STATELESS_METHODS = {"server/discover", "tools/list", "tools/call"}

# --- JSON-RPC error codes ---
PARSE_ERROR = -32700
INVALID_REQUEST = -32600
METHOD_NOT_FOUND = -32601
INVALID_PARAMS = -32602
INTERNAL_ERROR = -32603
# MCP-specific, added in 2026-07-28
HEADER_MISMATCH = -32020  # an Mcp-* HTTP header disagrees with the JSON body
UNSUPPORTED_PROTOCOL_VERSION = -32022

# 2026-07-28 wants real HTTP status codes for these errors, not just 200
ERROR_HTTP_STATUS = {
    PARSE_ERROR: 400,
    INVALID_REQUEST: 400,
    INVALID_PARAMS: 400,
    HEADER_MISMATCH: 400,
    UNSUPPORTED_PROTOCOL_VERSION: 400,
    METHOD_NOT_FOUND: 404,
}

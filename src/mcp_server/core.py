import asyncio
import inspect
import logging
import threading
from concurrent.futures import ThreadPoolExecutor

from pydantic import ValidationError

from .config import DEFAULT_TOOL_TIMEOUT, MAX_CONCURRENT_TOOLS, SERVER_INFO
from .protocol import (
    CLIENT_CAPABILITIES_KEY,
    HANDSHAKE,
    HANDSHAKE_METHODS,
    HANDSHAKE_VERSIONS,
    INTERNAL_ERROR,
    INVALID_PARAMS,
    INVALID_REQUEST,
    METHOD_NOT_FOUND,
    PROTOCOL_VERSION_KEY,
    SERVER_INFO_KEY,
    STATELESS,
    STATELESS_METHODS,
    STATELESS_VERSIONS,
    UNSUPPORTED_PROTOCOL_VERSION,
)
from .tools import build_tools

logger = logging.getLogger(__name__)


# --- Helpers ---
class RequestError(Exception):
    """Raise this anywhere inside the dispatcher to answer with a JSON-RPC error."""

    def __init__(self, code: int, message: str, data=None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.data = data


def error_response(request_id, code: int, message: str, data=None) -> dict:
    error = {"code": code, "message": message}
    if data is not None:
        error["data"] = data
    return {"jsonrpc": "2.0", "id": request_id, "error": error}


def tool_result(text: str, is_error: bool = False) -> dict:
    return {"content": [{"type": "text", "text": text}], "isError": is_error}


def is_stateless_request(message) -> bool:
    """True if this is a 2026-07-28 request: its params._meta names a protocol version.

    `initialize` never counts, since that method only exists in the handshake era."""
    if not isinstance(message, dict) or message.get("method") == "initialize":
        return False
    params = message.get("params")
    meta = params.get("_meta") if isinstance(params, dict) else None
    return isinstance(meta, dict) and PROTOCOL_VERSION_KEY in meta


def check_envelope(params: dict) -> None:
    """Validate the 2026-07-28 per-request envelope in params._meta."""
    meta = params.get("_meta")
    if not isinstance(meta, dict) or PROTOCOL_VERSION_KEY not in meta or CLIENT_CAPABILITIES_KEY not in meta:
        raise RequestError(
            INVALID_PARAMS, f"params._meta must carry {PROTOCOL_VERSION_KEY!r} and {CLIENT_CAPABILITIES_KEY!r}"
        )
    version = meta[PROTOCOL_VERSION_KEY]
    if not isinstance(version, str):
        raise RequestError(INVALID_PARAMS, "The protocol version in params._meta must be a string")
    if version not in STATELESS_VERSIONS:
        raise RequestError(
            UNSUPPORTED_PROTOCOL_VERSION,
            "Unsupported protocol version",
            {"supported": STATELESS_VERSIONS, "requested": version},
        )


class Session:
    """State for one client connection.

    stdio has one per process, SSE one per /sse stream, and Streamable HTTP one per
    Mcp-Session-Id. The first request picks the era: `initialize` starts a handshake
    session, a request with the 2026-07-28 `_meta` envelope starts a stateless one.
    The era can't change after that."""

    def __init__(self, era: str | None = None):
        self.era = era
        self.protocol_version = None  # agreed during `initialize`
        # Set by notifications/initialized. The spec only lets the *server* start
        # sending its own requests (sampling, elicitation...) after this, so
        # client requests are allowed as soon as `initialize` has been answered.
        self.initialized = False


class Dispatcher:
    """The transport-agnostic core. It doesn't know about stdio or HTTP.
    It takes a JSON message plus that connection's Session, and returns the
    JSON response (or None when no response should be sent).

    It runs on the event loop, so nothing here may block: everything is quick
    except the tools, and those are awaited (see start_tool)."""

    def __init__(
        self,
        tool_timeout: float = DEFAULT_TOOL_TIMEOUT,
        max_concurrent_tools: int = MAX_CONCURRENT_TOOLS,
    ):
        # Each Dispatcher gets its own copy, so changing one never affects another
        self.registered_tools = build_tools()
        self.tool_timeout = tool_timeout
        self.max_concurrent_tools = max_concurrent_tools
        # One slot per tool that is *really* running, timed-out ones included.
        # Bounded: releasing more slots than we acquired raises instead of silently growing the limit.
        self.tool_slots = threading.BoundedSemaphore(max_concurrent_tools)
        # Normal (`def`) tools run on these worker threads, so they can't freeze the event loop.
        # (A Python thread can't be killed: a timed-out tool keeps running until it ends.)
        # As many threads as slots, so an accepted call never queues inside the pool.
        self.executor = ThreadPoolExecutor(max_workers=max_concurrent_tools, thread_name_prefix="tool")

    async def handle_request(self, message, session: Session) -> dict | None:
        if not isinstance(message, dict):
            # JSON-RPC batches (arrays) were removed from MCP in 2025-06-18
            return error_response(None, INVALID_REQUEST, "Invalid Request: expected a single JSON object")

        if "method" not in message and ("result" in message or "error" in message):
            # A response from the client. We never send requests, so there's nothing to match it to.
            return None

        # Notifications have no id and never get a reply
        if "id" not in message:
            self.handle_notification(message, session)
            return None

        request_id = message["id"]
        if isinstance(request_id, bool) or not isinstance(request_id, (str, int)):
            return error_response(None, INVALID_REQUEST, "Invalid Request: id must be a string or an integer")

        try:
            result = await self.route(message, session)
            return {"jsonrpc": "2.0", "id": request_id, "result": result}
        except RequestError as e:
            return error_response(request_id, e.code, e.message, e.data)
        except Exception:
            # Safety net: a bug in the server costs one error reply, never the whole connection
            logger.exception("Unhandled error while processing %r", message.get("method"))
            return error_response(request_id, INTERNAL_ERROR, "Internal error")

    def handle_notification(self, message: dict, session: Session) -> None:
        method = message.get("method")
        if method == "notifications/initialized":
            if session.protocol_version is None:
                logger.warning("Ignoring notifications/initialized: the client hasn't sent initialize yet")
            else:
                session.initialized = True
                logger.info("Handshake complete (protocol %s)", session.protocol_version)
        else:
            logger.debug("Ignoring notification %r", method)

    async def route(self, message: dict, session: Session) -> dict:
        method = message.get("method")
        params = message.get("params")
        if message.get("jsonrpc") != "2.0" or not isinstance(method, str):
            raise RequestError(INVALID_REQUEST, 'Invalid Request: needs "jsonrpc": "2.0" and a string method')
        if params is None:
            params = {}
        if not isinstance(params, dict):
            raise RequestError(INVALID_PARAMS, "params must be an object")

        # The first request decides which era this session speaks
        if session.era is None:
            session.era = STATELESS if is_stateless_request(message) else HANDSHAKE

        if session.era == STATELESS:
            return await self.handle_stateless(method, params)
        return await self.handle_handshake(message, method, params, session)

    # 1. Handshake era (2024-11-05 ... 2025-11-25)
    async def handle_handshake(self, message: dict, method: str, params: dict, session: Session) -> dict:
        if is_stateless_request(message):
            raise RequestError(
                INVALID_REQUEST,
                "This session uses the initialize handshake; "
                "requests with the 2026-07-28 _meta envelope aren't accepted",
            )
        if method not in HANDSHAKE_METHODS:
            raise RequestError(METHOD_NOT_FOUND, "Method not found", method)

        if method == "initialize":
            return self.initialize(params, session)
        if method == "ping":
            return {}

        # Everything else needs a finished handshake first
        if session.protocol_version is None:
            raise RequestError(INVALID_REQUEST, "Server not initialized: send 'initialize' first")
        if method == "tools/list":
            return self.list_tools()
        return await self.call_tool(params)

    def initialize(self, params: dict, session: Session) -> dict:
        if session.protocol_version is not None:
            raise RequestError(INVALID_REQUEST, "Session is already initialized")

        requested = params.get("protocolVersion")
        if (
            not isinstance(requested, str)
            or not isinstance(params.get("capabilities"), dict)
            or not isinstance(params.get("clientInfo"), dict)
        ):
            raise RequestError(INVALID_PARAMS, "initialize needs protocolVersion, capabilities and clientInfo")

        # Version negotiation: use the client's version if we support it,
        # otherwise offer our newest and let the client decide whether to disconnect.
        negotiated = requested if requested in HANDSHAKE_VERSIONS else HANDSHAKE_VERSIONS[-1]
        session.protocol_version = negotiated
        client_name = params["clientInfo"].get("name")
        logger.info("initialize from %r: client asked for %s, using %s", client_name, requested, negotiated)

        return {
            "protocolVersion": negotiated,
            "capabilities": {"tools": {}},
            "serverInfo": SERVER_INFO,
        }

    # 2. Stateless era (2026-07-28)
    async def handle_stateless(self, method: str, params: dict) -> dict:
        if method == "initialize":
            raise RequestError(
                UNSUPPORTED_PROTOCOL_VERSION,
                "This session uses the 2026-07-28 protocol, which has no initialize handshake",
                {"supported": STATELESS_VERSIONS},
            )
        check_envelope(params)
        if method not in STATELESS_METHODS:
            raise RequestError(METHOD_NOT_FOUND, "Method not found", method)

        if method == "server/discover":
            result = {"supportedVersions": STATELESS_VERSIONS, "capabilities": {"tools": {}}}
        elif method == "tools/list":
            result = self.list_tools()
        else:
            result = await self.call_tool(params)

        if method in ("server/discover", "tools/list"):
            # These results are cacheable in 2026-07-28. 0 ms + private = "don't cache".
            result["ttlMs"] = 0
            result["cacheScope"] = "private"
        # There's no initialize response to carry serverInfo any more, so every
        # result names the server and says it is final.
        result["resultType"] = "complete"
        result["_meta"] = {SERVER_INFO_KEY: SERVER_INFO}
        return result

    # 3. Tools (same in both eras)
    def list_tools(self) -> dict:
        return {
            "tools": [
                {
                    "name": name,
                    "description": tool["description"],
                    "inputSchema": tool["input_model"].model_json_schema(),
                }
                for name, tool in self.registered_tools.items()
            ]
        }

    async def call_tool(self, params: dict) -> dict:
        name = params.get("name")
        arguments = params.get("arguments")
        if arguments is None:
            arguments = {}
        if not isinstance(name, str):
            raise RequestError(INVALID_PARAMS, "tools/call needs params.name (the tool name)")
        if name not in self.registered_tools:
            raise RequestError(INVALID_PARAMS, f"Unknown tool: {name}")
        if not isinstance(arguments, dict):
            raise RequestError(INVALID_PARAMS, "Tool arguments must be an object")
        tool = self.registered_tools[name]

        # From here on, problems are *tool* errors, not protocol errors: they go back
        # as a normal result with isError: true, so the model can read them and retry.
        try:
            args = tool["input_model"].model_validate(arguments)
        except ValidationError as e:
            problems = "; ".join(
                f"{'.'.join(str(part) for part in err['loc']) or 'arguments'}: {err['msg']}" for err in e.errors()
            )
            return tool_result(f"Invalid arguments for '{name}': {problems}", is_error=True)

        # Take a slot without waiting. If none is free, say so now rather than queue the call
        # where the client can't see it (and where its timeout wouldn't even have started).
        if not self.tool_slots.acquire(blocking=False):
            logger.warning("Tool %r rejected: %s tools already running", name, self.max_concurrent_tools)
            return tool_result(
                f"Server busy: {self.max_concurrent_tools} tools already running. Try again shortly.",
                is_error=True,
            )

        try:
            work = self.start_tool(tool["handler"], args)
        except Exception:
            self.tool_slots.release()  # never started, so nothing else will release it
            raise
        # asyncio.wait() only waits; it never raises the tool's own errors. That keeps "too slow"
        # apart from "the tool raised TimeoutError itself" (that's a normal failure below).
        try:
            done, _ = await asyncio.wait([work], timeout=self.tool_timeout)
        finally:
            # No effect if the tool has finished. Otherwise an async tool really stops here (at
            # its next await), but a tool on a thread runs on: we only stop listening to it.
            work.cancel()
        if not done:
            logger.warning("Tool %r timed out after %ss", name, self.tool_timeout)
            return tool_result(f"Tool '{name}' timed out after {self.tool_timeout}s", is_error=True)

        try:
            # The tool has finished: result() returns its answer, or re-raises its exception here
            answer = work.result()
        except (Exception, asyncio.CancelledError) as e:
            # CancelledError isn't an Exception. Here it can only come from inside the tool.
            logger.exception("Tool %r failed", name)
            return tool_result(f"Tool '{name}' failed: {str(e) or type(e).__name__}", is_error=True)
        return tool_result(answer)

    def start_tool(self, handler, args) -> asyncio.Future:
        """Start a tool that already holds a slot, without waiting for it.

        The slot is given back when the tool *really* ends, even long after a timeout.
        Callbacks run in the order they were added, so adding ours first means the slot is
        free before the caller sees the result: back-to-back calls never see "busy"."""
        if inspect.iscoroutinefunction(handler):
            # `async def` tool: runs on the event loop itself, no thread needed.
            # It must never block (time.sleep, requests...): that would freeze every client.
            work = asyncio.create_task(handler(args))
            work.add_done_callback(lambda _: self.tool_slots.release())
            return work

        # Normal `def` tool: may block, so it gets a worker thread. The callback goes on the
        # thread's own future; the asyncio one below counts as "done" as soon as we cancel it.
        future = self.executor.submit(handler, args)
        future.add_done_callback(lambda _: self.tool_slots.release())
        return asyncio.wrap_future(future)

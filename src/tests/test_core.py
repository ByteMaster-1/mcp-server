import asyncio
import sys
import threading
import time

import pytest

from mcp_server.config import DEFAULT_TOOL_TIMEOUT, MAX_CONCURRENT_TOOLS
from mcp_server.core import Dispatcher, Session
from mcp_server.protocol import (
    CLIENT_CAPABILITIES_KEY,
    HANDSHAKE_VERSIONS,
    PROTOCOL_VERSION_KEY,
    SERVER_INFO_KEY,
    STATELESS,
)

INITIALIZE = {
    "jsonrpc": "2.0",
    "id": 0,
    "method": "initialize",
    "params": {
        "protocolVersion": "2025-06-18",
        "capabilities": {},
        "clientInfo": {"name": "pytest", "version": "1.0"},
    },
}

# The 2026-07-28 per-request envelope
ENVELOPE = {PROTOCOL_VERSION_KEY: "2026-07-28", CLIENT_CAPABILITIES_KEY: {}}

ADD = {"a": 1, "b": 2}  # valid arguments for the add tool


def handle(dispatch, message, session):
    """Send one message from a normal (sync) test: start an event loop, get the reply, stop it."""
    return asyncio.run(dispatch.handle_request(message, session))


def initialized(tool_timeout: float = DEFAULT_TOOL_TIMEOUT, max_concurrent_tools: int = MAX_CONCURRENT_TOOLS):
    """A dispatcher plus a session that has finished the initialize handshake."""
    dispatch = Dispatcher(tool_timeout=tool_timeout, max_concurrent_tools=max_concurrent_tools)
    session = Session()
    handle(dispatch, INITIALIZE, session)
    return dispatch, session


def call_tool(name, arguments, request_id=3):
    return {
        "jsonrpc": "2.0",
        "id": request_id,
        "method": "tools/call",
        "params": {"name": name, "arguments": arguments},
    }


# --- Handshake ---


def test_initialize():
    dispatch = Dispatcher()
    response = handle(dispatch, INITIALIZE, Session())

    assert response["jsonrpc"] == "2.0"
    assert response["id"] == 0
    assert response["result"]["protocolVersion"] == "2025-06-18"
    assert response["result"]["serverInfo"]["name"] == "my-mcp-server"


@pytest.mark.parametrize(
    "requested, expected",
    [
        ("2024-11-05", "2024-11-05"),  # supported: echo it back
        ("2025-11-25", "2025-11-25"),
        ("1999-01-01", HANDSHAKE_VERSIONS[-1]),  # unknown: offer our newest
        ("2026-07-28", HANDSHAKE_VERSIONS[-1]),  # stateless-era version can't be negotiated via initialize
    ],
)
def test_initialize_negotiates_version(requested, expected):
    message = {**INITIALIZE, "params": {**INITIALIZE["params"], "protocolVersion": requested}}
    response = handle(Dispatcher(), message, Session())
    assert response["result"]["protocolVersion"] == expected


def test_initialize_needs_params():
    response = handle(Dispatcher(), {"jsonrpc": "2.0", "id": 1, "method": "initialize"}, Session())
    assert response["error"]["code"] == -32602


def test_initialize_twice_is_rejected():
    dispatch, session = initialized()
    response = handle(dispatch, INITIALIZE, session)
    assert response["error"]["code"] == -32600


def test_requests_before_initialize_are_rejected():
    response = handle(Dispatcher(), {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}, Session())
    assert response["error"]["code"] == -32600
    assert "not initialized" in response["error"]["message"]


def test_ping_works_before_initialize():
    response = handle(Dispatcher(), {"jsonrpc": "2.0", "id": 1, "method": "ping"}, Session())
    assert response["result"] == {}


def test_initialized_notification():
    dispatch, session = initialized()
    response = handle(dispatch, {"jsonrpc": "2.0", "method": "notifications/initialized"}, session)
    assert response is None  # notifications never get a reply
    assert session.initialized


# testing for not found message


def test_unknownMethod():
    dispatch, session = initialized()
    make_request = {"jsonrpc": "2.0", "id": 1, "method": "unknownMethod"}
    response = handle(dispatch, make_request, session)

    assert response["jsonrpc"] == "2.0"
    assert response["id"] == 1
    assert response["error"]["code"] == -32601
    assert response["error"]["message"] == "Method not found"


# --- Malformed messages: always an error reply, never an exception ---


@pytest.mark.parametrize(
    "message, code",
    [
        ([{"jsonrpc": "2.0", "id": 1, "method": "ping"}], -32600),  # batch
        ({"jsonrpc": "2.0", "id": 1}, -32600),  # no method
        ({"id": 1, "method": "ping"}, -32600),  # no jsonrpc
        ({"jsonrpc": "2.0", "id": None, "method": "ping"}, -32600),  # null id
        ({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": None}, -32602),
        ({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": [1, 2]}, -32602),
        (call_tool(["not", "a", "string"], {}), -32602),
        (call_tool("add", "not an object"), -32602),
    ],
)
def test_malformed_messages(message, code):
    dispatch, session = initialized()
    response = handle(dispatch, message, session)
    assert response["error"]["code"] == code


def test_unexpected_bug_becomes_internal_error(monkeypatch):
    dispatch, session = initialized()

    def broken():
        raise RuntimeError("bug in list_tools")

    monkeypatch.setattr(dispatch, "list_tools", broken)
    response = handle(dispatch, {"jsonrpc": "2.0", "id": 9, "method": "tools/list"}, session)
    assert response["error"] == {"code": -32603, "message": "Internal error"}


# --- Tools ---


def test_unknownTool():
    dispatch, session = initialized()
    response = handle(dispatch, call_tool("unknownTool", {"a": 20, "b": 30}, request_id=2), session)

    assert response["jsonrpc"] == "2.0"
    assert response["id"] == 2
    assert response["error"]["code"] == -32602
    assert response["error"]["message"] == "Unknown tool: unknownTool"


# 1. The Pytest Way (Data-Driven Testing for valid calls)
@pytest.mark.parametrize(
    "tool_name, args, expected",
    [
        ("add", {"a": 20, "b": 30}, "50"),
        ("add", {"a": -5, "b": 5}, "0"),
        ("add", {"a": 0, "b": 0}, "0"),
    ],
)
def test_all_tools_valid(tool_name, args, expected):
    dispatch, session = initialized()
    response = handle(dispatch, call_tool(tool_name, args), session)
    assert response["jsonrpc"] == "2.0"
    assert response["id"] == 3
    assert response["result"]["isError"] is False
    assert response["result"]["content"][0]["text"] == expected


# Bad arguments are a *tool* error (isError: true), so the model can read it and retry
@pytest.mark.parametrize(
    "args",
    [
        {"a": "foo", "b": "bar"},  # used to return "foobar"
        {"a": "5", "b": 1},  # strings are not integers
        {"a": 1.5, "b": 1},
        {"a": True, "b": 1},
        {"a": 5},  # b is required; used to silently default to 0
    ],
)
def test_add_rejects_invalid_arguments(args):
    dispatch, session = initialized()
    response = handle(dispatch, call_tool("add", args), session)
    assert response["result"]["isError"] is True
    assert "Invalid arguments" in response["result"]["content"][0]["text"]


# 2. The Dynamic Loop Way (Testing failure modes for ALL registered tools)
def test_all_tools_enforce_required_args():
    dispatch, session = initialized()
    for tool_name, tool in dispatch.registered_tools.items():
        if not tool["input_model"].model_json_schema().get("required"):
            continue
        response = handle(dispatch, call_tool(tool_name, {}), session)
        assert response["result"]["isError"] is True, tool_name


def test_tool_crash_is_a_tool_error():
    dispatch, session = initialized()

    def crash(args):
        raise ValueError("boom")

    dispatch.registered_tools["add"]["handler"] = crash
    response = handle(dispatch, call_tool("add", {"a": 1, "b": 2}), session)
    assert response["result"]["isError"] is True
    assert "boom" in response["result"]["content"][0]["text"]


def test_slow_tool_times_out():
    dispatch, session = initialized(tool_timeout=0.1)

    def slow_tool(args):
        time.sleep(0.2)  # longer than the 0.1s timeout
        return "done"

    dispatch.registered_tools["add"]["handler"] = slow_tool
    response = handle(dispatch, call_tool("add", {"a": 1, "b": 2}), session)
    assert response["result"]["isError"] is True
    assert "timed out" in response["result"]["content"][0]["text"]


def test_tool_raising_timeout_error_is_a_failure_not_our_timeout():
    # e.g. the tool's own network call timed out: report the tool's error, not ours
    dispatch, session = initialized()

    def tool_with_own_timeout(args):
        raise TimeoutError("upstream API took too long")

    dispatch.registered_tools["add"]["handler"] = tool_with_own_timeout
    response = handle(dispatch, call_tool("add", {"a": 1, "b": 2}), session)
    text = response["result"]["content"][0]["text"]
    assert response["result"]["isError"] is True
    assert "upstream API took too long" in text
    assert "timed out after" not in text


def test_tools_list():
    dispatch, session = initialized()
    response = handle(dispatch, {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}, session)
    assert response["jsonrpc"] == "2.0"
    tools = {t["name"]: t for t in response["result"]["tools"]}
    assert "add" in tools
    assert tools["add"]["inputSchema"]["type"] == "object"
    assert tools["add"]["inputSchema"]["required"] == ["a", "b"]


# --- Stateless era (2026-07-28) ---


def stateless(method, params=None, request_id=1):
    return {
        "jsonrpc": "2.0",
        "id": request_id,
        "method": method,
        "params": {**(params or {}), "_meta": ENVELOPE},
    }


def test_discover_needs_no_handshake():
    response = handle(Dispatcher(), stateless("server/discover"), Session())
    result = response["result"]
    assert result["supportedVersions"] == ["2026-07-28"]
    assert result["capabilities"] == {"tools": {}}
    assert result["resultType"] == "complete"
    assert result["_meta"][SERVER_INFO_KEY]["name"] == "my-mcp-server"


def test_stateless_tool_call_needs_no_handshake():
    params = {"name": "add", "arguments": {"a": 2, "b": 3}}
    response = handle(Dispatcher(), stateless("tools/call", params), Session())
    assert response["result"]["content"][0]["text"] == "5"
    assert response["result"]["resultType"] == "complete"


def test_stateless_unsupported_version():
    message = stateless("tools/list")
    message["params"]["_meta"] = {**ENVELOPE, PROTOCOL_VERSION_KEY: "2099-01-01"}
    response = handle(Dispatcher(), message, Session())
    assert response["error"]["code"] == -32022
    assert response["error"]["data"] == {"supported": ["2026-07-28"], "requested": "2099-01-01"}


def test_stateless_envelope_needs_capabilities():
    message = stateless("tools/list")
    message["params"]["_meta"] = {PROTOCOL_VERSION_KEY: "2026-07-28"}
    response = handle(Dispatcher(), message, Session())
    assert response["error"]["code"] == -32602


def test_stateless_session_rejects_requests_without_envelope():
    response = handle(Dispatcher(), {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}, Session(era=STATELESS))
    assert response["error"]["code"] == -32602


def test_ping_does_not_exist_in_stateless_era():
    response = handle(Dispatcher(), stateless("ping"), Session())
    assert response["error"]["code"] == -32601


def test_discover_does_not_exist_in_handshake_era():
    response = handle(Dispatcher(), {"jsonrpc": "2.0", "id": 1, "method": "server/discover"}, Session())
    assert response["error"]["code"] == -32601


def test_era_is_fixed_by_the_first_request():
    # A stateless session refuses initialize...
    dispatch, session = Dispatcher(), Session()
    handle(dispatch, stateless("server/discover"), session)
    response = handle(dispatch, INITIALIZE, session)
    assert response["error"]["code"] == -32022

    # ...and a handshake session refuses envelope requests
    dispatch, session = initialized()
    response = handle(dispatch, stateless("tools/list"), session)
    assert response["error"]["code"] == -32600


def test_busy_when_all_tool_slots_are_taken():
    dispatch, session = initialized(tool_timeout=0.1, max_concurrent_tools=1)
    release = threading.Event()

    def stuck_tool(args):
        release.wait(5)  # stays "running" until the test says so (5s is only a safety net)
        return "done"

    dispatch.registered_tools["add"]["handler"] = stuck_tool

    # 1. Times out, but its thread is still running, so it still holds the only slot
    first = handle(dispatch, call_tool("add", {"a": 1, "b": 2}, request_id=1), session)
    assert "timed out" in first["result"]["content"][0]["text"]

    # 2. Rejected straight away: the timeout did not free the slot
    second = handle(dispatch, call_tool("add", {"a": 1, "b": 2}, request_id=2), session)
    assert second["result"]["isError"] is True
    assert "busy" in second["result"]["content"][0]["text"]

    # 3. Let the stuck tool finish; its slot comes back (wait up to 1s for that thread)
    release.set()
    assert dispatch.tool_slots.acquire(timeout=1)
    dispatch.tool_slots.release()

    third = handle(dispatch, call_tool("add", {"a": 1, "b": 2}, request_id=3), session)
    assert third["result"]["isError"] is False
    assert third["result"]["content"][0]["text"] == "done"


@pytest.fixture
def fast_thread_switching():
    """Make Python switch threads far more often, so rare thread races show up in a test."""
    old = sys.getswitchinterval()
    sys.setswitchinterval(1e-6)
    yield
    sys.setswitchinterval(old)


def test_back_to_back_calls_never_see_busy(fast_thread_switching):
    """A finished call must free its slot before its result is returned."""
    dispatch, session = initialized(max_concurrent_tools=1)

    async def many_calls():  # one event loop for all of them: starting 2000 would be slow
        for request_id in range(2000):
            response = await dispatch.handle_request(call_tool("add", ADD, request_id=request_id), session)
            assert response["result"]["isError"] is False, response

    asyncio.run(many_calls())


def test_timed_out_call_that_never_started_frees_its_slot():
    dispatch, session = initialized(tool_timeout=0.1, max_concurrent_tools=1)
    release = threading.Event()
    dispatch.executor.submit(release.wait, 5)  # keep the only worker thread busy, without a slot

    response = handle(dispatch, call_tool("add", ADD), session)
    assert "timed out" in response["result"]["content"][0]["text"]
    assert dispatch.tool_slots.acquire(blocking=False)
    release.set()


# --- Async tools and simultaneous calls ---


def text_of(response):
    return response["result"]["content"][0]["text"]


def test_async_tool_runs_on_the_event_loop_and_normal_tool_on_a_thread():
    dispatch, session = initialized()

    async def async_tool(args):
        return threading.current_thread().name

    def normal_tool(args):
        return threading.current_thread().name

    dispatch.registered_tools["add"]["handler"] = async_tool
    assert text_of(handle(dispatch, call_tool("add", ADD), session)) == threading.current_thread().name
    dispatch.registered_tools["add"]["handler"] = normal_tool
    assert text_of(handle(dispatch, call_tool("add", ADD), session)).startswith("tool")


def test_timed_out_async_tool_is_really_stopped():
    """Unlike a thread, it can be cancelled: its cleanup runs and its slot comes back."""
    dispatch, session = initialized(tool_timeout=0.05, max_concurrent_tools=1)
    cleaned_up = []

    async def hanging_tool(args):
        try:
            await asyncio.sleep(60)
        finally:
            cleaned_up.append(True)

    async def scenario():
        dispatch.registered_tools["add"]["handler"] = hanging_tool
        first = await dispatch.handle_request(call_tool("add", ADD), session)
        assert "timed out" in text_of(first)
        await asyncio.sleep(0.01)  # let the cancelled tool wind down
        assert cleaned_up == [True]
        assert dispatch.tool_slots.acquire(blocking=False)

    asyncio.run(scenario())


@pytest.mark.parametrize(
    "error, expected", [(ValueError("boom"), "boom"), (asyncio.CancelledError(), "CancelledError")]
)
def test_async_tool_crash_is_a_tool_error(error, expected):
    dispatch, session = initialized(max_concurrent_tools=1)

    async def crash(args):
        raise error

    dispatch.registered_tools["add"]["handler"] = crash
    response = handle(dispatch, call_tool("add", ADD), session)
    assert response["result"]["isError"] is True
    assert expected in text_of(response)
    assert dispatch.tool_slots.acquire(blocking=False)  # a crash frees the slot too


@pytest.mark.parametrize("kind", ["normal", "async"])
def test_ten_simultaneous_calls_with_eight_slots(kind):
    dispatch, session = initialized(max_concurrent_tools=8)

    def normal_tool(args):
        time.sleep(0.2)
        return "done"

    async def async_tool(args):
        await asyncio.sleep(0.2)
        return "done"

    dispatch.registered_tools["add"]["handler"] = normal_tool if kind == "normal" else async_tool

    async def scenario():
        calls = [dispatch.handle_request(call_tool("add", ADD, request_id=i), session) for i in range(10)]
        return [text_of(response) for response in await asyncio.gather(*calls)]

    texts = asyncio.run(scenario())
    assert texts.count("done") == 8
    assert sum("busy" in text for text in texts) == 2


def test_ping_is_answered_while_a_normal_tool_blocks():
    dispatch, session = initialized()
    release = threading.Event()

    def blocking_tool(args):
        release.wait(5)
        return "done"

    dispatch.registered_tools["add"]["handler"] = blocking_tool

    async def scenario():
        slow = asyncio.create_task(dispatch.handle_request(call_tool("add", ADD), session))
        await asyncio.sleep(0.05)  # the tool is now blocking its thread
        ping = await dispatch.handle_request({"jsonrpc": "2.0", "id": 1, "method": "ping"}, session)
        assert ping["result"] == {}
        assert not slow.done()  # the ping overtook it
        release.set()
        assert text_of(await slow) == "done"

    asyncio.run(scenario())

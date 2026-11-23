"""All tools the server offers. core.py imports from here; nothing here imports core."""

from .arithmetic import AddArguments, tool_add


def build_tools() -> dict:
    """Return a fresh registry on every call, so one Dispatcher (or test) changing
    its tools can never affect another."""
    return {
        "add": {
            "description": "Add two integers together.",
            "input_model": AddArguments,
            "handler": tool_add,
        },
    }

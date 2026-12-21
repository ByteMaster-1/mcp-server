import asyncio
import json
import logging
import sys

from ..core import Dispatcher, Session, error_response
from ..protocol import PARSE_ERROR


def send(response: dict) -> None:
    sys.stdout.write(json.dumps(response) + "\n")
    sys.stdout.flush()


async def serve() -> None:
    # stdout is the protocol channel, so logs must go to stderr
    logging.basicConfig(level=logging.INFO, stream=sys.stderr)
    dispatch = Dispatcher()
    # stdio serves exactly one client (the process that launched us), so one session
    session = Session()

    # Reading stdin blocks, so it happens on a thread; "" means the client closed it.
    # One message at a time: the next line is read once this one has been answered.
    while line := await asyncio.to_thread(sys.stdin.readline):
        line = line.strip()
        if not line:
            continue

        try:
            message = json.loads(line)
        except json.JSONDecodeError:
            # Reply and keep reading: one bad line must not take the server down
            send(error_response(None, PARSE_ERROR, "Parse error"))
            continue

        response_dict = await dispatch.handle_request(message, session)
        # Notifications (and responses from the client) get no reply
        if response_dict is not None:
            send(response_dict)


def main() -> None:
    asyncio.run(serve())


if __name__ == "__main__":
    main()

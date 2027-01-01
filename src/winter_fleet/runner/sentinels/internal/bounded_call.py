"""A blocking hub call held to a whole-call deadline."""

from __future__ import annotations

import contextvars
import threading
from collections.abc import Callable
from concurrent.futures import Future

from winter_fleet.runner.hub.client import HubClientError


def call_within[T](seconds: float, call: Callable[[], T]) -> T:
    """``call``'s answer, or :class:`HubClientError` once ``seconds`` have passed. The call is then left to its own
    timeouts on a daemon thread and its answer dropped, so it must be safe to send again."""
    answer: Future[T] = Future()
    context = contextvars.copy_context()

    def run() -> None:
        try:
            answer.set_result(context.run(call))
        except BaseException as exc:
            answer.set_exception(exc)

    threading.Thread(target=run, name="sentinel-hub-call", daemon=True).start()
    try:
        return answer.result(seconds)
    except TimeoutError as exc:
        raise HubClientError(f"no whole answer within {seconds:.1f} seconds") from exc

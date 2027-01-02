"""A wake socket served on an event loop of its own, for a driver that is synchronous."""

from __future__ import annotations

import asyncio
import threading
from collections.abc import Callable, Coroutine
from pathlib import Path

from winter_fleet.runner.sentinels.internal.wake_socket import Wake, WakeSocket

_ANSWER_SECONDS = 10.0


class WakeSocketThread:
    """Opens with :meth:`open` and serves until :meth:`close`. Each change to the wake is made on the loop's own
    thread and has taken effect when its call returns."""

    def __init__(self, client: Path, *, name: str) -> None:
        self._socket = WakeSocket(client, name=name)
        self._name = name

    @property
    def secret(self) -> str:
        return self._socket.secret

    def open(self) -> Path:
        self._loop = asyncio.new_event_loop()
        self._thread = threading.Thread(target=self._loop.run_forever, name=f"wake-socket-{self._name}", daemon=True)
        self._thread.start()
        try:
            self._await(self._socket.__aenter__())
        except BaseException:
            self._stop()
            raise
        return self._socket.path

    def register(self, wake: Wake) -> None:
        self._call(lambda: self._socket.register(wake))

    def started(self) -> None:
        self._call(self._socket.started)

    def close(self) -> None:
        """Refuse every command waiting or still to come, then remove the socket."""
        try:
            self._await(self._socket.__aexit__(None, None, None))
        finally:
            self._stop()

    def _call(self, change: Callable[[], None]) -> None:
        async def run() -> None:
            change()

        self._await(run())

    def _await[T](self, work: Coroutine[object, object, T]) -> T:
        return asyncio.run_coroutine_threadsafe(work, self._loop).result(_ANSWER_SECONDS)

    def _stop(self) -> None:
        self._loop.call_soon_threadsafe(self._loop.stop)
        self._thread.join(_ANSWER_SECONDS)
        if not self._thread.is_alive():
            self._loop.close()

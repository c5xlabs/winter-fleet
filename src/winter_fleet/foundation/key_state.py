"""Access key states shown by the hub."""

from typing import Literal

KeyState = Literal["live", "expiring-soon", "expired", "ended"]

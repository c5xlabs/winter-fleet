"""The choices a caller can make for work that acts on the hub."""

from typing import Literal

type RunAsKind = Literal["builder", "person", "identity"]

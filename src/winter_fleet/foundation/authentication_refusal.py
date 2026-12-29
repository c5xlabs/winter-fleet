"""Discriminators sharing the authentication-required response shape."""

from typing import Literal

AuthenticationRefusal = Literal["urn:blizzard:problem:authentication-required", "urn:blizzard:problem:step-ended"]

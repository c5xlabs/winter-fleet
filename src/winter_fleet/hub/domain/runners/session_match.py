"""Whether a runner's harnesses can run a session: one rule, for a graph's sessions and a sentinel's."""

from __future__ import annotations

from collections.abc import Sequence

from winter_fleet.foundation.model_support import model_supported
from winter_fleet.foundation.node_steps import TIER_PREFIX
from winter_fleet.hub.domain.runners.registration import RunnerCapability


def session_runs_on(capabilities: Sequence[RunnerCapability], harnesses: Sequence[str], model: Sequence[str]) -> bool:
    """Whether an available capability serves the session: a default one when it names no harness, else one for a
    named harness, which, when the model pin is strict, must also carry a pinned entry as a tier or supported model."""
    available = [capability for capability in capabilities if capability.available]
    if not harnesses:
        return any(capability.default for capability in available)
    strict = bool(model) and (len(harnesses) > 1 or any(entry.startswith(TIER_PREFIX) for entry in model))
    for harness_id in harnesses:
        capability = next((c for c in available if c.harness_id == harness_id), None)
        if capability is None:
            continue
        if strict and not any(
            entry in capability.tiers or model_supported(entry, capability.supported_models) for entry in model
        ):
            continue
        return True
    return False

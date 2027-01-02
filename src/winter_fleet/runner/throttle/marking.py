"""Writing one usage-limit mark: on the subscription the runner spends, or on the runner itself when it spends none.
A chunk's invocation and a sentinel's are marked alike, so the floor holds the runner back for either."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from winter_fleet.foundation.roles import domain_model
from winter_fleet.foundation.token_redaction import redact_tokens
from winter_fleet.runner.harness.usage import UsageLimit
from winter_fleet.runner.leases.overload import InvocationKind
from winter_fleet.runner.throttle.usage_limits import (
    IWriteRunnerUsageLimitRepository,
    IWriteSubscriptionUsageLimitRepository,
    UsageLimitMark,
)
from winter_fleet.runner.usage.repository import ExternalUsageSampleSummary, IReadExternalUsageRepository


@domain_model
@dataclass(frozen=True)
class LimitedInvocation:
    """The invocation that met the limit, which a mark is unique on. A sentinel's names its conversation and the lease
    version it held there."""

    owner_id: str
    epoch: int
    generation: int
    kind: InvocationKind


@dataclass(frozen=True)
class UsageLimitMarks:
    """Marks limits for a runner spending ``subscription``, or none."""

    subscription: str | None
    runner: IWriteRunnerUsageLimitRepository
    subscriptions: IWriteSubscriptionUsageLimitRepository
    samples: IReadExternalUsageRepository

    def mark(self, limit: UsageLimit, *, harness_id: str, invocation: LimitedInvocation, at: datetime) -> None:
        """Write one mark. An invocation already marked writes nothing, so a replay after a crash is a no-op."""
        slug = self.subscription
        sample = self.samples.external_usage_sample_at(slug, at) if slug is not None else None
        held = _held_window(sample, limit.resets_at)
        mark = UsageLimitMark(
            marked_at=at,
            resets_at=limit.resets_at,
            window=held[0] if held is not None else None,
            window_resets_at=held[1] if held is not None else None,
            harness_id=harness_id,
            detail=redact_tokens(limit.detail),
            lease_id=invocation.owner_id,
            epoch=invocation.epoch,
            generation=invocation.generation,
            invocation_kind=invocation.kind,
        )
        if slug is None:
            self.runner.record_usage_limit_mark(mark)
        else:
            self.subscriptions.record_usage_limit_mark(slug, mark)


def _held_window(sample: ExternalUsageSampleSummary | None, resets_at: datetime | None) -> tuple[str, datetime] | None:
    """The window the limit fell in, and its period's reset: the one whose reset, in the newest sample at or before the
    mark, is the reset the harness named, to the minute — ``None`` when the harness named none, no sample stands, or no
    window carries it."""
    if sample is None or resets_at is None:
        return None
    named = _to_minute(resets_at)
    return next(((w.window, w.resets_at) for w in sample.windows if _to_minute(w.resets_at) == named), None)


def _to_minute(at: datetime) -> datetime:
    return at.replace(second=0, microsecond=0)

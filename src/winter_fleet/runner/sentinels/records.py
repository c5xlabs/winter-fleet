"""What a finished or killed sentinel run left behind, read through its harness: its transcript, the usage it is
charged, and the usage limit it met."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, replace
from datetime import datetime
from pathlib import Path
from typing import Protocol

from winter_fleet.foundation.clock import IClock
from winter_fleet.foundation.logging import get_logger
from winter_fleet.foundation.roles import domain_model
from winter_fleet.runner.harness.registry import (
    IHarnessLifecycleAndVerdictRegistry,
    IHarnessLifecycleRegistry,
    IHarnessTranscriptSourceRegistry,
    IHarnessUsageAccountingRegistry,
    IHarnessUsageLimitsRegistry,
    UnavailableHarnessError,
    UnknownHarnessError,
)
from winter_fleet.runner.harness.transcript import IHarnessTranscriptSource, NullTranscriptSource
from winter_fleet.runner.harness.usage import SessionCostBasis, UsageLimit, UsageSample
from winter_fleet.runner.hub.sentinel_lease import SentinelSession
from winter_fleet.runner.lifecycle.session import rotation_breach
from winter_fleet.runner.sentinels.internal.conversation_files import read_captured
from winter_fleet.runner.usage.repository import InvocationCost, derive_invocation_cost, effective_model

_log = get_logger("winter_fleet.runner.sentinels")

#: A conversation's runs of the model are counted from here: one for each event, and one more for each merge of notes.
FIRST_INVOCATION = 1


class SentinelHarnesses(
    IHarnessLifecycleRegistry,
    IHarnessLifecycleAndVerdictRegistry,
    IHarnessUsageAccountingRegistry,
    IHarnessUsageLimitsRegistry,
    IHarnessTranscriptSourceRegistry,
    Protocol,
):
    """What ending a run reads of the registry."""


class RecordsConversationUsage(Protocol):
    def conversation_cost_basis(self, conversation_id: str, *, before: int) -> SessionCostBasis: ...

    def record_conversation_usage(
        self, *, conversation_id: str, generation: int, sample: UsageSample, cost: InvocationCost, recorded_at: datetime
    ) -> bool: ...


@domain_model
@dataclass(frozen=True)
class RunOutput:
    """One run's captured standard output and its transcript, as they stood once it was over."""

    stdout: str
    lines: Sequence[str]


@domain_model
@dataclass(frozen=True)
class RunIdentity:
    """Whose run it was, the ``generation``-th of its conversation, whose transcript had ``lines_before`` when it began.
    The settings are ``None`` for a run another process launched."""

    conversation_id: str
    harness_id: str
    session_id: str
    cwd: Path
    opened_at: datetime
    version: str | None = None
    model: str | None = None
    effort: str | None = None
    generation: int = FIRST_INVOCATION
    lines_before: int = 0


@dataclass(frozen=True)
class RunRecords:
    """Reads runs through ``harnesses`` and charges them to their conversations."""

    harnesses: SentinelHarnesses
    usage: RecordsConversationUsage
    clock: IClock

    def transcript(self, run: RunIdentity) -> IHarnessTranscriptSource:
        """Where the run's harness writes its transcript; one with nothing in it when the harness is gone."""
        try:
            return self.harnesses.transcript_source(run.harness_id)
        except (UnknownHarnessError, UnavailableHarnessError):
            return NullTranscriptSource()

    def output(self, run: RunIdentity, stdout: Path) -> RunOutput:
        lines = self.transcript(run).read_raw_lines(run.session_id, spawn_cwd=str(run.cwd))
        return RunOutput(read_captured(stdout), lines[run.lines_before :])

    def concluded(self, run: RunIdentity, output: RunOutput) -> bool:
        """Whether the run printed its own result, and so ended itself."""
        try:
            return self.harnesses.lifecycle_and_verdict(run.harness_id).has_usable_output(output.stdout)
        except (UnknownHarnessError, UnavailableHarnessError):
            return False

    def orphan(self, run: RunIdentity) -> None:
        """Stop the turn of a killed run when it can outlive its process."""
        try:
            self.harnesses.lifecycle(run.harness_id).orphan(run.session_id)
        except (UnknownHarnessError, UnavailableHarnessError) as exc:
            _log.warning("killed sentinel's harness unavailable", harness_id=run.harness_id, detail=str(exc))

    def limit(self, run: RunIdentity, output: RunOutput) -> UsageLimit | None:
        try:
            classifier = self.harnesses.usage_limits(run.harness_id)
        except (UnknownHarnessError, UnavailableHarnessError):
            return None
        return classifier.classify_usage_limit(output.stdout, output.lines, self.clock.now())

    def rotation(self, run: RunIdentity, session: SentinelSession) -> str | None:
        """The bound of ``session`` it is past once ``run`` is over, judged as a graph's session pool is, or
        ``None``. Each signal is read only when it is bounded."""
        rotate = session.session_rotate
        if rotate is None:
            return None
        source, cwd = self.transcript(run), str(run.cwd)
        return rotation_breach(
            rotate,
            context_tokens=None
            if rotate.max_context_tokens is None
            else source.context_tokens(run.session_id, spawn_cwd=cwd),
            invocations=run.generation,
            transcript_bytes=None
            if rotate.max_transcript_bytes is None
            else source.size_bytes(run.session_id, spawn_cwd=cwd),
        )

    def charge(self, run: RunIdentity, output: RunOutput) -> None:
        """Record what the run used: its own result's figures, else the transcript summed for a run cut short. A run
        that left neither used nothing that can be told, and writes no row."""
        sample = self._sample(run, output)
        if sample is None:
            return
        self.usage.record_conversation_usage(
            conversation_id=run.conversation_id,
            generation=run.generation,
            sample=sample,
            # A harness may charge a resumed turn against the whole session, which is the conversation's alone.
            cost=derive_invocation_cost(
                sample, self.usage.conversation_cost_basis(run.conversation_id, before=run.generation)
            ),
            recorded_at=self.clock.now(),
        )

    def _sample(self, run: RunIdentity, output: RunOutput) -> UsageSample | None:
        try:
            harness = self.harnesses.usage_accounting(run.harness_id)
        except (UnknownHarnessError, UnavailableHarnessError) as exc:
            _log.warning("sentinel usage not recorded", conversation_id=run.conversation_id, detail=str(exc))
            return None
        observed = harness.observed_model(output.lines) if run.model is None else None
        model = effective_model(run.model, observed)
        now = self.clock.now()
        sample = harness.parse_usage(
            output.stdout,
            "sentinel",
            model=model,
            transcript_lines=output.lines,
            invocation_start=run.opened_at,
            invocation_end=now,
        )
        if sample is None and output.lines:
            sample = harness.sum_transcript_usage(
                output.lines,
                "sentinel",
                model=model,
                observed=observed,
                invocation_start=run.opened_at,
                invocation_end=now,
            )
        if sample is None:
            return None
        effort = harness.launched_effort(run.model, run.effort)
        return replace(sample, harness_id=run.harness_id, harness_version=run.version, effort=effort)

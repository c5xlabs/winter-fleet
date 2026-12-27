"""Accountability belongs only to detail reads."""

from winter_fleet.wire.cadence import CadenceView
from winter_fleet.wire.chunk import ChunkStatusView, ChunkSummary
from winter_fleet.wire.sse import SSE_FRAME_MODELS


def test_summaries_and_live_frames_carry_no_accountability() -> None:
    for model in (ChunkSummary, ChunkStatusView, CadenceView, *SSE_FRAME_MODELS.values()):
        schema = model.model_json_schema(mode="serialization")
        for shape in (schema, *schema.get("$defs", {}).values()):
            assert {"accountable", "accountable_history"}.isdisjoint(shape.get("properties", {})), model

"""Accountability belongs only to detail reads."""

from winter_fleet.foundation.accountable_causes import AccountableCause
from winter_fleet.wire.cadence import CadenceView
from winter_fleet.wire.chunk import AccountableView, ChunkStatusView, ChunkSummary
from winter_fleet.wire.sse import SSE_FRAME_MODELS


def test_summaries_and_live_frames_carry_no_accountability() -> None:
    for model in (ChunkSummary, ChunkStatusView, CadenceView, *SSE_FRAME_MODELS.values()):
        schema = model.model_json_schema(mode="serialization")
        for shape in (schema, *schema.get("$defs", {}).values()):
            assert {"accountable", "accountable_history"}.isdisjoint(shape.get("properties", {})), model


def test_accountability_causes_are_open_on_the_wire() -> None:
    schema = AccountableView.model_json_schema(mode="serialization")
    assert schema["properties"]["cause"]["x-blizzard-open"] is True
    assert set(schema["$defs"]["AccountableCause"]["enum"]) == {cause.value for cause in AccountableCause}
    payload = {"person": {"user_id": "usr_a", "name": "ada"}, "cause": "future-cause", "at": "2026-01-01T00:00:00Z"}
    assert AccountableView.model_validate(payload).model_dump(mode="json") == payload

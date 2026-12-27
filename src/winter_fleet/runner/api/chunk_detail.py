"""The runner-local chunk-detail pass-through proxy — read, pause, resume.

Read-only over its services (``bzh:controller-read-only``): all three routes forward to the
hub URL of the runner they are served under."""

from __future__ import annotations

from dishka.integrations.fastapi import FromDishka, inject_sync
from fastapi import APIRouter, status

from winter_fleet.runner.api.hub_proxy import RELAYED_REFUSALS, HubProxies
from winter_fleet.runner.api.signed_in import SignedIn
from winter_fleet.runner.api.work_ref_links import hub_work_ref_url
from winter_fleet.runner.auth.session import RunnerSession
from winter_fleet.wire.chunk import ChunkDetail, ChunkSummary, FleetChunkPauseRequest

router = APIRouter(prefix="/api", tags=["runner"])


def _acting_for(session: RunnerSession) -> dict[str, object] | None:
    """The body naming the person ``session`` signed in; none when it holds no id."""
    if session.user_id is None:
        return None
    return FleetChunkPauseRequest(by_user_id=session.user_id).model_dump(mode="json")


@router.get("/chunks/{chunk_id}", response_model=ChunkDetail, responses=RELAYED_REFUSALS)
@inject_sync
def get_chunk(chunk_id: str, proxies: FromDishka[HubProxies]) -> ChunkDetail:
    """Forward a chunk's detail read to the hub — the whole aggregate, including
    transition history, artifacts, and the open escalation."""
    proxy = proxies.named("chunk-detail")
    upstream = proxy.get(f"/api/fleet/chunks/{chunk_id}")
    detail = ChunkDetail.model_validate(upstream.json())
    for ref in detail.work_refs:
        ref.web_url = hub_work_ref_url(ref.source, ref.web_url, proxy.config.hub_url)
    return detail


@router.post(
    "/chunks/{chunk_id}/pause",
    response_model=ChunkSummary,
    status_code=status.HTTP_202_ACCEPTED,
    responses=RELAYED_REFUSALS,
)
@inject_sync
def pause_chunk(chunk_id: str, proxies: FromDishka[HubProxies], session: SignedIn) -> ChunkSummary:
    """Forward a chunk pause to the hub for the signed-in person. ``403`` when they may not control the chunk there,
    ``409`` when the chunk is not in a pausable state."""
    upstream = proxies.named("chunk-detail").post(f"/api/fleet/chunks/{chunk_id}/pause", json_body=_acting_for(session))
    return ChunkSummary.model_validate(upstream.json())


@router.post(
    "/chunks/{chunk_id}/resume",
    response_model=ChunkSummary,
    status_code=status.HTTP_202_ACCEPTED,
    responses=RELAYED_REFUSALS,
)
@inject_sync
def resume_chunk(chunk_id: str, proxies: FromDishka[HubProxies], session: SignedIn) -> ChunkSummary:
    """Forward a chunk resume to the hub for the signed-in person. ``403`` when they may not control the chunk there."""
    upstream = proxies.named("chunk-detail").post(
        f"/api/fleet/chunks/{chunk_id}/resume", json_body=_acting_for(session)
    )
    return ChunkSummary.model_validate(upstream.json())

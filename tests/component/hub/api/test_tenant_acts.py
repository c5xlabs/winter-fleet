"""Who changed the tenant's runners, hosts, members and invitations, and who asked for its upkeep (component tier).

Each such request writes one act naming the record as it was called then, in the change's own transaction, and a
request that changes nothing writes none. An invitation's link never reaches an act, nor does a token."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from tests.support.act_story import ActStory, Recorded
from tests.support.analytics_events_world import record_transcript, tool_turn
from tests.support.reach_seeds import seed_member_with, seed_role
from tests.support.scaffolding import emitted_events, ingest, seed_user
from winter_fleet.auth_core import Permission, Role
from winter_fleet.hub.domain.execution.fleet import FleetService
from winter_fleet.hub.domain.runners.host_enrollment import HostEnrollmentService
from winter_fleet.hub.store.internal.act_store import ActStore

_ADD, _PAUSE, _RETIRE, _MANAGE = "runner:add", "runner:pause", "runner:retire", "user:manage"


@pytest.fixture
def story(tmp_path: Path) -> ActStory:
    return ActStory(tmp_path)


def test_a_runner_writes_its_acts(story: ActStory) -> None:
    assert story.did("POST", "/api/runners", {"name": "rust-1"}) == [Recorded("runner.add", _ADD, "rust-1")]
    minted, runner = story.answer["token"], f"/api/runners/{story.answer['runner_id']}"
    assert story.did("POST", f"{runner}/enrollments") == [Recorded("runner.enroll", _ADD, "rust-1")]
    rotated = story.answer["token"]

    assert story.did("POST", f"{runner}/pause", {}) == [Recorded("runner.pause", _PAUSE, "rust-1")]
    told = len(emitted_events(story.hub))
    assert story.did("POST", f"{runner}/pause", {}) == []
    assert len(emitted_events(story.hub)) == told
    assert story.did("POST", f"{runner}/resume", {}) == [Recorded("runner.resume", _PAUSE, "rust-1")]
    assert story.did("POST", f"{runner}/resume", {}) == []
    assert story.did("POST", f"{runner}/token-revocations", {}) == [Recorded("runner.revoke_token", _RETIRE, "rust-1")]
    assert story.did("POST", f"{runner}/retire", {}) == [Recorded("runner.retire", _RETIRE, "rust-1")]
    assert story.did("POST", f"{runner}/retire", {}) == []
    assert story.did("POST", f"{runner}/reinstate", {}) == [Recorded("runner.reinstate", _RETIRE, "rust-1")]

    everything = repr([tuple(row) for row in story.acts()])
    assert minted not in everything and rotated not in everything


def test_a_host_writes_its_acts(story: ActStory) -> None:
    story.did("POST", "/api/runners", {"name": "rust-1"})
    runner_id = story.answer["runner_id"]
    story.did("POST", "/api/hosts", {"name": "desk"})
    assert story.did("POST", "/api/hosts", {"name": "attic"}) == [Recorded("host.add", _ADD, "attic")]
    host = f"/api/hosts/{story.answer['host_id']}"

    first: dict[str, Any] = {"front": True}
    assert story.did("POST", f"{host}/move", first) == [Recorded("host.move", _ADD, "attic")]
    assert story.did("POST", f"{host}/move", first) == []
    placed = {"runner_ids": [runner_id]}
    assert story.did("POST", f"{host}/adoptions", placed) == [Recorded("host.adopt", _ADD, "attic")]
    assert story.did("POST", f"{host}/releases", placed) == [Recorded("host.release", _ADD, "attic")]
    assert story.did("POST", f"{host}/enrollments") == [Recorded("host.enroll", _ADD, "attic")]
    assert story.did("POST", f"{host}/token-revocations", {}) == [Recorded("host.revoke_token", _RETIRE, "attic")]

    added = {"name": "rust-2", "host_id": host.rsplit("/", 1)[1]}
    assert story.did("POST", "/api/runners", added) == [Recorded("runner.add", _ADD, "rust-2")]
    retired = story.did("POST", f"{host}/retire", {})  # all at one instant, so in no order
    assert sorted(retired, key=lambda act: act.kind) == [
        Recorded("host.retire", _RETIRE, "attic"),
        Recorded("runner.retire", _RETIRE, "rust-2"),
    ]
    assert story.did("POST", f"{host}/retire", {}) == []


def test_a_host_changing_a_runner_of_its_own_writes_no_act(story: ActStory) -> None:
    story.did("POST", "/api/hosts", {"name": "attic"})
    token = story.answer["token"]
    before = story.acts()
    story.hub.client.cookies.clear()

    path = "/api/fleet/host/runners"
    added = story.hub.client.post(path, json={"name": "rust-1"}, headers={"Authorization": f"Bearer {token}"})

    assert added.status_code == 201, added.text
    assert story.acts() == before


def test_a_member_writes_an_act_for_a_grant_and_a_revocation(story: ActStory) -> None:
    grace = seed_user(story.hub, username="grace", role=Role.GUEST)
    member = f"/api/members/{grace.user_id}"

    assert story.did("PUT", member, {"role": "contributor"}) == [Recorded("member.grant", _MANAGE, "grace")]
    assert story.did("PUT", member, {"role": "contributor"}) == []
    assert story.did("DELETE", member) == [Recorded("member.revoke", _MANAGE, "grace")]
    assert story.acts()[-1].subject_id == grace.user_id


def test_an_invitation_writes_its_acts_and_never_its_link(story: ActStory) -> None:
    invited = {"email": "grace@example.com", "role": "guest"}
    assert story.did("POST", "/api/invitations", invited) == [
        Recorded("invitation.issue", _MANAGE, "grace@example.com")
    ]
    issued = story.answer
    invitation = f"/api/invitations/{issued['invitation']['invitation_id']}/revocations"
    assert story.did("POST", invitation) == [Recorded("invitation.revoke", _MANAGE, "grace@example.com")]

    before = story.acts()
    assert story.send("POST", invitation).status_code == 409
    assert story.acts() == before
    assert issued["token"] not in repr([tuple(row) for row in before])


def test_a_re_derive_writes_an_act_only_when_it_derives_something(
    story: ActStory, monkeypatch: pytest.MonkeyPatch
) -> None:
    chunk = ingest(story.hub, [{"source": "default", "ref": "1"}])
    path = "/api/analytics/re-derive"
    assert story.did("POST", path, {}) == []
    turn = tool_turn(0, "Read", {"file_path": "src/a.py"}, timestamp="2026-08-12T09:00:00Z")
    push = story.hub.client.post(
        "/api/fleet/transcripts", json={"runner_id": "r1", "records": [record_transcript(chunk, turns=[turn])]}
    )
    assert push.status_code == 200, push.text
    before = story.rows()
    body = {"segment_id": "sg_1"}
    with monkeypatch.context() as patch:

        def fail(self: ActStore, act: Any, *, transaction: Any) -> None:
            raise RuntimeError("act failed")

        patch.setattr(ActStore, "record", fail)
        with pytest.raises(RuntimeError, match="act failed"):
            story.send("POST", path, body)
    assert story.rows() == before
    assert story.did("POST", path, body) == [Recorded("transcript_events.re_derive", "analytics:admin", "sg_1")]
    assert story.answer["derived"] == 1
    assert story.did("POST", path, {}) == []


def test_pause_and_enrollment_name_the_registration_in_the_unit(
    story: ActStory, monkeypatch: pytest.MonkeyPatch
) -> None:
    pause = FleetService.set_paused
    enroll = HostEnrollmentService.enroll

    def stale_runner(service: FleetService, registration: Any, **kwargs: Any) -> Any:
        return pause(service, replace(registration, name="old"), **kwargs)

    def stale_host(service: HostEnrollmentService, host: Any, **kwargs: Any) -> Any:
        return enroll(service, replace(host, name="old"), **kwargs)

    monkeypatch.setattr(FleetService, "set_paused", stale_runner)
    monkeypatch.setattr(HostEnrollmentService, "enroll", stale_host)
    story.did("POST", "/api/runners", {"name": "worker"})
    assert story.did("POST", f"/api/runners/{story.answer['runner_id']}/pause", {}) == [
        Recorded("runner.pause", _PAUSE, "worker")
    ]
    story.did("POST", "/api/hosts", {"name": "desk"})
    assert story.did("POST", f"/api/hosts/{story.answer['host_id']}/enrollments") == [
        Recorded("host.enroll", _ADD, "desk")
    ]


def test_a_sweep_pass_writes_the_act_of_whoever_asked_for_it(story: ActStory) -> None:
    before = len(story.acts())
    assert story.did("POST", "/api/sweeps/cadence/passes") == [Recorded("sweep.pass", "analytics:admin", "cadence")]
    assert story.send("POST", "/api/sweeps/tenant_teardown/passes").status_code == 422
    assert story.send("POST", "/api/sweeps/nope/passes").status_code == 404
    assert len(story.acts()) == before + 1


@pytest.mark.parametrize(
    ("method", "path", "body"),
    [
        ("POST", "/api/runners", {"name": "rust-1"}),
        ("POST", "/api/hosts", {"name": "attic"}),
        ("POST", "/api/invitations", {"email": "grace@example.com", "role": "guest"}),
        ("PUT", "/api/members/{grace}", {"role": "contributor"}),
        ("POST", "/api/runners/{runner}/retire", {}),
        ("POST", "/api/runners/{runner}/pause", {}),
        ("POST", "/api/hosts/{host}/retire", {}),
        ("POST", "/api/hosts/{host}/move", {"front": True}),
    ],
)
def test_a_change_whose_act_fails_to_land_lands_nothing(
    story: ActStory, monkeypatch: pytest.MonkeyPatch, method: str, path: str, body: dict[str, Any]
) -> None:
    grace = seed_user(story.hub, username="grace", role=Role.GUEST).user_id
    story.did("POST", "/api/hosts", {"name": "first"})
    story.did("POST", "/api/runners", {"name": "rust-0"})
    runner = story.answer["runner_id"]
    story.did("POST", "/api/hosts", {"name": "desk"})
    named = path.format(grace=grace, runner=runner, host=story.answer["host_id"])
    before = story.rows()
    record = ActStore.record

    def record_then_fail(self: ActStore, act: Any, *, transaction: Any) -> None:
        record(self, act, transaction=transaction)
        raise RuntimeError("the unit fails")

    monkeypatch.setattr(ActStore, "record", record_then_fail)
    with pytest.raises(RuntimeError, match="the unit fails"):
        story.send(method, named, body)

    after = story.rows()
    assert {name for name in after if after[name] != before[name]} == set()


def test_an_act_names_the_member_who_did_it_and_not_the_admin(story: ActStory) -> None:
    headers = seed_member_with(
        story.hub, "grace", {None: seed_role(story.hub, [Permission.FLEET_VIEW, Permission.RUNNER_ADD])}
    )
    story.hub.client.cookies.clear()

    assert story.hub.client.post("/api/runners", json={"name": "rust-1"}, headers=headers).status_code == 201

    act = story.acts()[-1]
    assert (act.kind, act.subject_name) == ("runner.add", "rust-1")
    assert act.user_id != story.user.user_id

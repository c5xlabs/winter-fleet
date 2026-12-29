"""Tenant key lifetime through settings, history and configuration documents."""

from pathlib import Path

import pytest

from tests.support.config_inputs import FLAG_REGISTRY
from tests.support.scaffolding import HubHarness, build_hub
from winter_fleet.foundation.flags import resolve_flags

_FIELD = "max_key_lifetime_days"
_EXPORT = "/api/config/export/complete?include_key_lifetime=true"


@pytest.fixture
def hub(tmp_path: Path) -> HubHarness:
    flags = resolve_flags(FLAG_REGISTRY, "hub", {"access-keys": True}).flags
    return build_hub(tmp_path, flags=flags)


def test_limit_is_nullable_bounded_and_audited(hub: HubHarness) -> None:
    client = hub.client
    for value in (0, 366, True, 1.5):
        assert client.patch("/api/settings", json={_FIELD: value}).status_code == 422
    for revision, days in enumerate((1, 365, None), start=2):
        result = client.patch("/api/settings", json={_FIELD: days})
        assert result.status_code == 200, result.text
        assert result.json()["revision"] == revision
        assert client.get("/api/settings").json()[_FIELD] == days
    changes = client.get("/api/config/changes", params={"record_kind": "tenant_settings"}).json()["changes"]
    assert [(d["old"], d["new"]) for c in changes for d in c["diff"] if d["field"] == _FIELD] == [
        (365, None),
        (1, 365),
        (None, 1),
    ]


def test_document_round_trip_omission_and_clear(hub: HubHarness) -> None:
    client = hub.client
    for settings, expected in [({_FIELD: 30}, 30), ({"default_graph": "next"}, 30), ({_FIELD: None}, None)]:
        result = client.post("/api/config/apply", json={"version": 3, "settings": settings})
        assert result.status_code == 200, result.text
        assert client.get("/api/settings").json()[_FIELD] == expected
        assert _FIELD not in client.get("/api/config/export/complete?version=3").json()["settings"]
        exported = client.get(_EXPORT).json()
        assert exported["settings"][_FIELD] == expected
    assert client.patch("/api/settings", json={_FIELD: 30}).status_code == 200
    applied = client.post("/api/config/apply", json=exported)
    assert applied.status_code == 200, applied.text
    assert client.get("/api/settings").json()[_FIELD] is None


def test_dark_setting_is_ignored_on_both_doors(tmp_path: Path) -> None:
    client = build_hub(tmp_path).client
    edit = {_FIELD: 30}
    assert client.patch("/api/settings", json=edit).json()[_FIELD] is None
    result = client.post("/api/config/apply", json={"version": 3, "settings": edit})
    assert result.status_code == 200, result.text
    settings = client.get("/api/settings").json()
    assert (settings[_FIELD], settings["revision"]) == (None, 1)
    assert _FIELD not in client.get(_EXPORT).json()["settings"]


def test_dark_edits_cannot_clear_a_stored_limit(hub: HubHarness, tmp_path: Path) -> None:
    assert hub.client.patch("/api/settings", json={_FIELD: 61}).status_code == 200
    dark = build_hub(tmp_path).client
    assert dark.get("/api/settings").json()[_FIELD] is None
    assert dark.patch("/api/settings", json={_FIELD: None, "default_graph": "next"}).json()[_FIELD] is None
    assert dark.post("/api/config/apply", json={"version": 3, "settings": {_FIELD: None}}).status_code == 200
    assert _FIELD not in dark.get(_EXPORT).json()["settings"]
    visible = hub.client.get("/api/settings").json()
    assert (visible[_FIELD], visible["default_graph"]) == (61, "next")

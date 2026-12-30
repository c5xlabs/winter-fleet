"""RFC 8628 machine and browser requests through the wired hub."""

import re
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
import sqlalchemy as sa
from fastapi.testclient import TestClient

from tests.support.config_inputs import FLAG_REGISTRY
from tests.support.reach_seeds import builtin_role
from tests.support.scaffolding import (
    HubHarness,
    build_hub,
    hub_scoped,
    seed_membership,
    seed_project,
    seed_session,
    seed_user,
)
from winter_fleet.auth_core import Role
from winter_fleet.foundation.flags import resolve_flags
from winter_fleet.hub.auth.models import User
from winter_fleet.hub.store import schema

_FLAGS = resolve_flags(FLAG_REGISTRY, "hub", {"access-keys": True, "project-access": True}).flags
_ROOT = "/api/auth/device"
_FORM = {"client_id": "winter-cli", "machine_name": "build-box"}
_GRANT = "urn:ietf:params:oauth:grant-type:device_code"
_SESSION = {"grant": {"kind": "session"}}
_ORIGIN = "http://testserver"
_IP = "203.0.113.7"


@pytest.fixture
def hub(tmp_path: Path) -> HubHarness:
    return _hub(tmp_path)


def _hub(path: Path, public_url: str | None = None) -> HubHarness:
    hub = build_hub(path, auth_mode="oauth", flags=_FLAGS, public_url=public_url)
    assert hub.app is not None
    hub.client = TestClient(hub.app, client=(_IP, 50000))
    return hub


@pytest.fixture
def person(hub: HubHarness) -> User:
    return seed_user(hub, username="ada", role=Role.CONTRIBUTOR)


def _browser(hub: HubHarness, user: User) -> dict[str, str]:
    return {"Cookie": f"bz_session={seed_session(hub, user)}", "Origin": _ORIGIN}


def _machine(hub: HubHarness, path: str, form: dict[str, str], status: int = 200) -> dict[str, Any]:
    response = hub.client.post(f"{_ROOT}/{path}", data=form)
    assert response.status_code == status, response.text
    assert response.headers["cache-control"] == "no-store"
    if path == "token" and status == 200:
        assert response.headers.get("pragma") == "no-cache"
    body: dict[str, Any] = response.json()
    assert "verification_uri_complete" not in body
    return body


def _code(hub: HubHarness) -> dict[str, Any]:
    return _machine(hub, "code", _FORM)


def _token(code: str) -> dict[str, str]:
    return {"client_id": "winter-cli", "grant_type": _GRANT, "device_code": code}


def _poll(hub: HubHarness, code: str, error: str | None = None) -> dict[str, Any]:
    body = _machine(hub, "token", _token(code), 400 if error else 200)
    if error:
        assert body["error"] == error and "access_token" not in body
    else:
        assert body["token_type"] == "Bearer"
    return body


@pytest.mark.parametrize("public_url", [None, "https://hub.example.org"])
def test_machine_codes_and_activation_url(tmp_path: Path, public_url: str | None) -> None:
    hub = _hub(tmp_path, public_url)
    body = _code(hub)
    assert body["verification_uri"] == f"{public_url or _ORIGIN}/activate"
    assert body["expires_in"] == 600 and body["interval"] == 5
    assert re.fullmatch(r"[A-HJ-NP-Z2-9]{4}-[A-HJ-NP-Z2-9]{4}", body["user_code"])
    assert body["device_code"] and body["device_code"] != body["user_code"]
    with hub.engine.connect() as conn:
        stored = conn.execute(sa.select(schema.device_requests)).mappings().one()
    assert body["device_code"] not in str(stored)
    assert body["user_code"].replace("-", "") not in str(stored)


def test_each_early_poll_adds_five_seconds(hub: HubHarness) -> None:
    code = _code(hub)["device_code"]
    _poll(hub, code, "authorization_pending")
    for seconds in (4, 9):
        hub.clock.advance(timedelta(seconds=seconds))
        _poll(hub, code, "slow_down")
    hub.clock.advance(timedelta(seconds=15))
    _poll(hub, code, "authorization_pending")
    hub.clock.advance(timedelta(seconds=572))
    _poll(hub, code, "expired_token")


def test_machine_errors(hub: HubHarness) -> None:
    duplicate = hub.client.post(
        f"{_ROOT}/code",
        content="machine_name=one&machine_name=two&client_id=winter-cli",
        headers={"Content-Type": "application/x-www-form-urlencoded"},
    )
    assert duplicate.status_code == 400 and duplicate.json()["error"] == "invalid_request"
    assert duplicate.headers["cache-control"] == "no-store"
    for name in ("", "a" * 65, "no\nline"):
        assert _machine(hub, "code", {**_FORM, "machine_name": name}, 400)["error"] == "invalid_request"
    assert _machine(hub, "code", {**_FORM, "client_id": "other"}, 400)["error"] == "invalid_client"
    token = _token(_machine(hub, "code", {**_FORM, "machine_name": "x" * 64})["device_code"])
    for form, error in (
        (_token("never-issued"), "invalid_grant"),
        ({**token, "grant_type": "password"}, "unsupported_grant_type"),
        ({**token, "client_id": "other"}, "invalid_client"),
        ({"grant_type": _GRANT, "client_id": "winter-cli"}, "invalid_request"),
    ):
        assert _machine(hub, "token", form, 400)["error"] == error


def test_code_bucket_per_address(hub: HubHarness) -> None:
    for _ in range(10):
        _code(hub)
    assert _machine(hub, "code", _FORM, 429)["error"] == "slow_down"
    assert hub.app is not None
    other = TestClient(hub.app, client=("203.0.113.8", 50000))
    assert other.post(f"{_ROOT}/code", data=_FORM).status_code == 200
    hub.clock.advance(timedelta(seconds=6))
    _code(hub)
    assert _machine(hub, "code", _FORM, 429)["error"] == "slow_down"


def _lookup(hub: HubHarness, headers: dict[str, str], code: str, status: int = 200) -> dict[str, Any]:
    response = hub.client.post(f"{_ROOT}/lookups", headers=headers, json={"user_code": code})
    assert response.status_code == status, response.text
    body: dict[str, Any] = response.json()
    if status == 404:
        assert body["type"].endswith(":no-such-code")
    return body


def _request(hub: HubHarness, headers: dict[str, str]) -> tuple[dict[str, Any], str]:
    asked = hub.clock.now()
    code = _code(hub)
    result = _lookup(hub, headers, code["user_code"].lower().replace("-", ""))
    assert result["machine_name"] == "build-box" and result["address"] == _IP
    assert datetime.fromisoformat(result["asked_at"]) == asked
    assert datetime.fromisoformat(result["expires_at"]) == asked + timedelta(seconds=600)
    assert result["request_id"].startswith("dev_")
    return code, f"{_ROOT}/requests/{result['request_id']}"


def _key(hub: HubHarness, role: Role = Role.GUEST) -> dict[str, Any]:
    area = {"kind": "project", "project_id": seed_project(hub.engine, "winter")}
    key = {"name": "builder", "acts_as": {"kind": "person", "role_id": builtin_role(hub, role), "area": area}}
    return {"grant": {"kind": "key", "tenant_id": hub.tenant, "key": key}}


def test_session_is_spent_once(hub: HubHarness, person: User) -> None:
    headers = _browser(hub, person)
    code, path = _request(hub, headers)
    assert hub.client.post(f"{path}/approval", headers=headers, json=_SESSION).status_code == 204
    duplicate = hub.client.post(f"{path}/approval", headers=headers, json=_SESSION)
    assert duplicate.status_code == 409 and duplicate.json()["type"].endswith(":already-decided")
    token = _poll(hub, code["device_code"])
    assert token["kind"] == "session"
    bearer = {"Authorization": f"Bearer {token['access_token']}"}
    assert hub.client.get("/api/chunks", headers=bearer).status_code == 200
    _poll(hub, code["device_code"], "invalid_grant")
    _lookup(hub, headers, code["user_code"], 404)
    denied = hub.client.post(f"{path}/denial", headers=headers)
    assert denied.status_code == 409 and denied.json()["type"].endswith(":already-decided")


@pytest.mark.parametrize("state", ["expired", "denied", "withdrawn"])
def test_dead_code(hub: HubHarness, person: User, state: str) -> None:
    headers = _browser(hub, person)
    code, path = _request(hub, headers)
    if state == "expired":
        hub.clock.advance(timedelta(seconds=600))
        _poll(hub, code["device_code"], "expired_token")
    else:
        if state == "withdrawn":
            assert hub.client.post(f"{path}/approval", headers=headers, json=_SESSION).status_code == 204
        assert hub.client.post(f"{path}/denial", headers=headers).status_code == 204
        _poll(hub, code["device_code"], "access_denied")
    _lookup(hub, headers, code["user_code"], 404)


def test_project_guest_key_created_at_poll_by_approver(hub: HubHarness, person: User) -> None:
    headers = _browser(hub, person)
    code, path = _request(hub, headers)
    seed_project(hub.engine, "blizzard")
    grant = _key(hub)
    assert hub.client.post(f"{path}/approval", headers=headers, json=grant).status_code == 204
    assert hub.client.get("/api/keys", headers=headers).json() == []
    token = _poll(hub, code["device_code"])
    assert token["kind"] == "key" and token["tenant_id"] == hub.tenant
    assert token["access_token"].startswith("wfk_")
    bearer = {"Authorization": f"Bearer {token['access_token']}"}
    assert hub.client.get("/api/projects/winter", headers=bearer).status_code == 200
    assert hub.client.patch("/api/projects/winter", headers=bearer, json={"description": "no"}).status_code == 403
    assert hub.client.get("/api/projects/blizzard", headers=bearer).status_code == 404
    acts = schema.acts.c
    query = sa.select(acts.user_id, acts.via).where(
        acts.kind == "key.create", acts.subject_id == token["key"]["key_id"]
    )
    with hub.engine.connect() as conn:
        assert conn.execute(hub_scoped(query)).one() == (person.user_id, "session")
    _poll(hub, code["device_code"], "invalid_grant")


@pytest.mark.parametrize("remove", [False, True])
def test_key_authority_rechecked(hub: HubHarness, person: User, remove: bool) -> None:
    admin = seed_user(hub, username="manager", role=Role.ADMIN)
    manager = {"Authorization": f"Bearer {seed_session(hub, admin)}"}
    headers = _browser(hub, person)
    code, path = _request(hub, headers)
    grant = _key(hub, Role.CONTRIBUTOR)
    assert hub.client.post(f"{path}/approval", headers=headers, json=grant).status_code == 204
    member = f"/api/members/{person.user_id}"
    hub.clock.advance(timedelta(seconds=1))
    if remove:
        assert hub.client.delete(member, headers=manager).status_code == 204
        hub.clock.advance(timedelta(seconds=1))
        seed_membership(hub.engine, hub.tenant, person.user_id, Role.CONTRIBUTOR, at=hub.clock.now())
    else:
        assert hub.client.put(member, headers=manager, json={"role": "guest"}).status_code == 200
        _, another = _request(hub, headers)
        refusal = hub.client.post(f"{another}/approval", headers=headers, json=grant)
        assert refusal.status_code == 403 and refusal.json()["type"].endswith(":permission-required")
    result = _poll(hub, code["device_code"], "access_denied")
    if not remove:
        assert "permission-required" in result["error_description"]
    assert hub.client.get("/api/tenant/keys", headers=manager).json() == []


@pytest.mark.parametrize("per_address", [False, True])
def test_failed_entry_budget(hub: HubHarness, per_address: bool) -> None:
    user = seed_user(hub, username="reader", role=Role.GUEST)
    for index in range(3 if per_address else 1):
        caller = seed_user(hub, username=f"reader{index}", role=Role.GUEST) if per_address else user
        headers = _browser(hub, caller)
        for _ in range(10):
            _lookup(hub, headers, "AAAA-2222", 404)
    headers = _browser(hub, user)
    _lookup(hub, headers, "AAAA-2222", 429)
    hub.clock.advance(timedelta(seconds=601))
    _lookup(hub, headers, "AAAA-2222", 404)


@pytest.mark.parametrize(
    ("public_url", "origin"),
    [
        ("https://hub.example.org:443", "https://hub.example.org"),
        ("http://hub.example.org:80", "http://hub.example.org"),
        ("https://[2001:0db8:0:0:0:0:0:1]:443", "https://[2001:db8::1]"),
        ("https://bücher.example.org:443", "https://xn--bcher-kva.example.org"),
    ],
)
def test_browser_serialized_origin(tmp_path: Path, public_url: str, origin: str) -> None:
    scheme, host = origin.split("://")
    hub = _hub(tmp_path, public_url)
    person = seed_user(hub, username="ada", role=Role.CONTRIBUTOR)
    headers = {**_browser(hub, person), "Origin": origin}
    code = _code(hub)
    for foreign in (
        f"{origin}:8443",
        f"{scheme}://other.example.org",
        f"{scheme}://user@{host}",
        f"{origin}\\other",
        f"{origin}/path",
        f"{origin}:bad",
    ):
        _lookup(hub, {**headers, "Origin": foreign}, code["user_code"], 403)
    duplicate = hub.client.post(
        f"{_ROOT}/lookups", headers=[*headers.items(), ("Origin", origin)], json={"user_code": code["user_code"]}
    )
    assert duplicate.status_code == 403
    result = _lookup(hub, headers, code["user_code"])
    path = f"{_ROOT}/requests/{result['request_id']}"
    assert hub.client.post(f"{path}/approval", headers=headers, json=_SESSION).status_code == 204
    assert hub.client.post(f"{path}/denial", headers=headers).status_code == 204


def test_browser_routes_require_cookie_and_own_origin(hub: HubHarness, person: User) -> None:
    headers = _browser(hub, person)
    code, path = _request(hub, headers)
    issued = hub.client.post("/api/keys", headers=headers, json=_key(hub)["grant"]["key"])
    assert issued.status_code == 201, issued.text
    for caller in (
        {"Origin": _ORIGIN, "Authorization": f"Bearer {issued.json()['value']}"},
        {"Origin": _ORIGIN, "Authorization": f"Bearer {seed_session(hub, person)}"},
        {**headers, "Origin": "https://foreign.example"},
        {"Cookie": headers["Cookie"]},
    ):
        for url, body in (
            (f"{_ROOT}/lookups", {"user_code": code["user_code"]}),
            (f"{path}/approval", _SESSION),
            (f"{path}/denial", None),
        ):
            assert hub.client.post(url, headers=caller, json=body).status_code in (401, 403)
    _poll(hub, code["device_code"], "authorization_pending")


def test_flag_hides_device_routes(tmp_path: Path) -> None:
    hub = build_hub(tmp_path, auth_mode="oauth")
    assert hub.app is not None
    paths = hub.app.openapi()["paths"]
    for path in ("code", "token", "lookups", "requests/dev_missing/approval", "requests/dev_missing/denial"):
        response = hub.client.post(f"{_ROOT}/{path}")
        assert response.status_code == 404 and response.json()["type"].endswith(":flag-off")
        assert response.json()["flag"] == "access-keys"
        assert response.headers["cache-control"] == "no-store"
        template = path.replace("dev_missing", "{request_id}")
        content = paths[f"{_ROOT}/{template}"]["post"]["responses"]["404"]["content"]
        assert set(content) == {response.headers["content-type"]} == {"application/problem+json"}
        schema = content["application/problem+json"]["schema"]
        variants = {item["$ref"].split("/")[-1] for item in schema.get("anyOf", [schema])}
        expected = {"HubFlagOffProblem"}
        if path not in ("code", "token"):
            expected.add("NoSuchCodeProblem")
        if path.endswith("/approval"):
            expected.add("GrantRefusedProblem")
        assert variants == expected


def test_sign_in_disabled(tmp_path: Path) -> None:
    hub = build_hub(tmp_path, flags=_FLAGS)
    for path, form in (("code", _FORM), ("token", _token("missing"))):
        assert _machine(hub, path, form, 409)["type"].endswith(":sign-in-disabled")
    for path, body in (
        ("lookups", {"user_code": "AAAA-2222"}),
        ("requests/dev_missing/approval", _SESSION),
        ("requests/dev_missing/denial", None),
    ):
        response = hub.client.post(f"{_ROOT}/{path}", headers={"Origin": _ORIGIN}, json=body)
        assert response.status_code == 409 and response.json()["type"].endswith(":sign-in-disabled")

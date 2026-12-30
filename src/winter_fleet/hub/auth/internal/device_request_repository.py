"""Device requests on the transaction holding the identity lock."""

from __future__ import annotations

from dataclasses import asdict
from datetime import timedelta
from typing import Literal, TypedDict

from pydantic import TypeAdapter
from sqlalchemy import ColumnElement, delete, insert, select, update

from winter_fleet.hub.auth.device_request import (
    DeviceGrant,
    DeviceRequest,
    IDeviceRequestRepository,
    KeyGrant,
    SessionGrant,
)
from winter_fleet.hub.auth.keys import ActsAs, AsIdentity, AsPerson
from winter_fleet.hub.auth.reach import TENANT, Project
from winter_fleet.hub.domain.projects.model import ProjectId
from winter_fleet.hub.store.borrowed import PinnedConnections
from winter_fleet.hub.store.schema import device_requests as requests
from winter_fleet.hub.tenancy import TenantId


class _Session(TypedDict):
    kind: Literal["session"]


class _Area(TypedDict):
    kind: Literal["tenant", "project"]
    project_id: str | None


class _Person(TypedDict):
    kind: Literal["person"]
    role_id: str
    area: _Area


class _Identity(TypedDict):
    kind: Literal["identity"]
    identity_id: str


class _Settings(TypedDict):
    name: str
    acts_as: _Person | _Identity
    expires_in_days: int | None
    replaces: str | None


class _Key(TypedDict):
    kind: Literal["key"]
    tenant_id: str
    key: _Settings


_stored: TypeAdapter[_Session | _Key | None] = TypeAdapter(_Session | _Key | None)


def _encode(grant: DeviceGrant | None) -> _Session | _Key | None:
    if grant is None:
        return None
    if isinstance(grant, SessionGrant):
        return {"kind": "session"}
    choice = grant.choice
    acts_as: _Person | _Identity
    if isinstance(choice, AsIdentity):
        acts_as = {"kind": "identity", "identity_id": choice.identity_id}
    else:
        project = choice.area.project_id if isinstance(choice.area, Project) else None
        acts_as = {
            "kind": "person",
            "role_id": choice.role_id,
            "area": {"kind": "project" if project is not None else "tenant", "project_id": project},
        }
    return {
        "kind": "key",
        "tenant_id": grant.tenant,
        "key": {"name": grant.name, "acts_as": acts_as, "expires_in_days": grant.days, "replaces": grant.replaces},
    }


def _decode(value: object) -> DeviceGrant | None:
    grant = _stored.validate_python(value, strict=True)
    if grant is None:
        return None
    if grant["kind"] == "session":
        return SessionGrant()
    key = grant["key"]
    requested = key["acts_as"]
    choice: ActsAs
    if requested["kind"] == "identity":
        choice = AsIdentity(requested["identity_id"])
    else:
        area = requested["area"]
        project = area["project_id"]
        if (area["kind"] == "project") != (project is not None):
            raise ValueError("Inconsistent device key area")
        choice = AsPerson(requested["role_id"], TENANT if project is None else Project(ProjectId(project)))
    return KeyGrant(TenantId(grant["tenant_id"]), key["name"], choice, key["expires_in_days"], key["replaces"])


class DeviceRequestRepository:
    def __init__(self, store: PinnedConnections) -> None:
        self._store = store

    def add(self, row: DeviceRequest) -> None:
        with self._store.write("add_device_request") as conn:
            cutoff = row.asked_at - timedelta(days=1)
            conn.execute(delete(requests).where(requests.c.expires_at <= cutoff))
            conn.execute(insert(requests).values({**asdict(row), "grant": _encode(row.grant)}))

    def _one(self, *conditions: ColumnElement[bool]) -> DeviceRequest | None:
        with self._store.read("device_request") as conn:
            row = conn.execute(select(requests).where(*conditions)).mappings().one_or_none()
            if row is None:
                return None
            fields = dict(row)
            fields["grant"] = _decode(row["grant"])
            return DeviceRequest(**fields)

    def by_id(self, request_id: str) -> DeviceRequest | None:
        return self._one(requests.c.request_id == request_id)

    def by_device(self, device_code_hash: str) -> DeviceRequest | None:
        return self._one(requests.c.device_code_hash == device_code_hash)

    def by_user(self, user_code_hash: str) -> DeviceRequest | None:
        return self._one(requests.c.user_code_hash == user_code_hash, requests.c.state == "pending")

    def save(self, row: DeviceRequest) -> None:
        with self._store.write("save_device_request") as conn:
            conn.execute(
                update(requests)
                .where(requests.c.request_id == row.request_id)
                .values(
                    polled_at=row.polled_at,
                    interval_seconds=row.interval_seconds,
                    state=row.state,
                    user_id=row.user_id,
                    grant=_encode(row.grant),
                )
            )

    def deny_membership(self, tenant: TenantId, user_id: str) -> None:
        with self._store.write("deny_device_requests") as conn:
            conn.execute(
                update(requests)
                .where(
                    requests.c.state == "approved",
                    requests.c.user_id == user_id,
                    requests.c.grant["kind"].as_string() == "key",
                    requests.c.grant["tenant_id"].as_string() == tenant,
                )
                .values(state="denied")
            )


_devices_conforms: type[IDeviceRequestRepository] = DeviceRequestRepository

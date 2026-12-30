"""Device requests on the transaction holding the identity lock."""

from __future__ import annotations

from dataclasses import asdict
from datetime import timedelta

from sqlalchemy import ColumnElement, delete, insert, select, update

from winter_fleet.hub.auth.device_request import DeviceRequest, IDeviceRequestRepository
from winter_fleet.hub.store.borrowed import PinnedConnections
from winter_fleet.hub.store.schema import device_requests as requests
from winter_fleet.hub.tenancy import TenantId


class DeviceRequestRepository:
    def __init__(self, store: PinnedConnections) -> None:
        self._store = store

    def add(self, row: DeviceRequest) -> None:
        with self._store.write("add_device_request") as conn:
            cutoff = row.asked_at - timedelta(days=1)
            conn.execute(delete(requests).where(requests.c.expires_at <= cutoff))
            conn.execute(insert(requests).values(**asdict(row)))

    def _one(self, *conditions: ColumnElement[bool]) -> DeviceRequest | None:
        with self._store.read("device_request") as conn:
            row = conn.execute(select(requests).where(*conditions)).mappings().one_or_none()
            return DeviceRequest(**dict(row)) if row is not None else None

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
                    grant=row.grant,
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

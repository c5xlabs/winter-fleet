"""Runner-lifetime renewal deadlines. A restarted runner renews unknown live leases immediately."""

from datetime import datetime, timedelta

from winter_fleet.runner.hub.client import HubClientError, IStepAccessHub

_INTERVAL = timedelta(minutes=5)


class StepRenewals:
    def __init__(self) -> None:
        self._due: dict[str, datetime | None] = {}

    def launched(self, lease_id: str, issued_at: datetime, granted: bool) -> None:
        self._due[lease_id] = issued_at + _INTERVAL if granted else None

    def retain(self, active: set[str]) -> None:
        for lease_id in self._due.keys() - active:
            del self._due[lease_id]

    def due(self, lease_id: str, now: datetime) -> bool:
        deadline = self._due.get(lease_id, now)
        return deadline is not None and now >= deadline

    def renew(self, hub: IStepAccessHub, lease_id: str, chunk_id: str, route_token: str, now: datetime) -> None:
        self._due[lease_id] = now + _INTERVAL
        try:
            if not hub.renew_step_access(chunk_id, route_token):
                self._due[lease_id] = None
        except HubClientError:
            return  # The route can renew even after expiry.

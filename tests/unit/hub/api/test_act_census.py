"""The census of the acts the tenant's routes record: a route under a gate or ``member()`` that changes something
answers for it, through a service that records its act. The rule takes no exemption; a route that changes nothing is
found to by what it reaches."""

from __future__ import annotations

from collections.abc import Callable
from typing import Annotated, Protocol

import pytest
from dishka.integrations.fastapi import FromDishka, inject_sync
from fastapi import APIRouter, Depends, FastAPI

from tests.support.act_census import RouteActs, breaches, census, reached_by
from tests.support.scaffolding import build_hub
from winter_fleet.auth_core import Permission
from winter_fleet.hub.api.access import gate, member
from winter_fleet.hub.auth.models import ResolvedIdentity
from winter_fleet.hub.auth.reach import Principal
from winter_fleet.hub.domain.accountability.model import Act
from winter_fleet.hub.domain.accountability.ports import IWriteActRepository
from winter_fleet.hub.domain.config.apply import IConfigApplyWriter
from winter_fleet.hub.domain.garden.findings.model import FindingExitService
from winter_fleet.hub.domain.kernel.transactions import IHubTransactions, LockedTransaction, ReadTransaction
from winter_fleet.hub.store.errors import HubStoreConnections


@pytest.fixture(scope="module")
def routes(tmp_path_factory: pytest.TempPathFactory) -> list[RouteActs]:
    """Every gated route of the hub."""
    return census(build_hub(tmp_path_factory.mktemp("census")).wired_app)


def test_every_gated_route_that_changes_something_records_its_act(routes: list[RouteActs]) -> None:
    assert [each.route for each in routes if each.unanswered] == []


def test_the_one_gated_route_that_changes_nothing_is_the_credential_check(routes: list[RouteActs]) -> None:
    """A walk that lost its way would find a route reaching nothing at all, and pass it."""
    changing = [each for each in routes if not each.route.startswith("GET ")]
    silent = [each.route for each in changing if not each.reached.writes and not each.reached.acts]
    assert silent == ["POST /api/credentials/{credential}/checks"]


class _IWriteLamps(Protocol):
    def light(self, name: str, *, transaction: LockedTransaction) -> None: ...

    def lit(self) -> list[str]: ...


class _IReadLamps(Protocol):
    def lit(self) -> list[str]: ...


class _LampService:
    def __init__(self, lamps: _IWriteLamps, transactions: IHubTransactions, acts: IWriteActRepository) -> None:
        self._lamps = lamps
        self._transactions = transactions
        self._acts = acts

    def light(self, name: str) -> None:
        with self._transactions.begin() as unit:
            self._lamps.light(name, transaction=unit.lock_set())

    def light_after_a_read(self, name: str) -> None:
        """Names an attribute on a unit's read side, a port that declares nothing of its own."""
        with self._transactions.begin() as unit:
            locked = unit.lock_set()
            seen: ReadTransaction = locked
            _lit_in(seen)
            self._lamps.light(name, transaction=locked)

    def light_without_recording(self, name: str) -> None:
        self.light(name)
        _unused = self._answer

    def light_for(self, name: str, act: Act, *, by: Principal) -> None:
        with self._transactions.begin() as unit:
            locked = unit.lock_set()
            self._lamps.light(name, transaction=locked)
            self._answer(act, locked)

    def _answer(self, act: Act, locked: LockedTransaction) -> None:
        self._acts.record(act, transaction=locked)


def _lit_in(transaction: ReadTransaction) -> object:
    return transaction.record  # pyright: ignore[reportAttributeAccessIssue, reportUnknownMemberType, reportUnknownVariableType]


class _LampRows:
    """Writes through the store with no write port between."""

    def __init__(self, store: HubStoreConnections) -> None:
        self._store = store

    def light(self) -> None:
        with self._store.write("light"):
            pass


_CONFIG_EDIT = Depends(gate(Permission.CONFIG_EDIT))


def _seeded(add: APIRouter) -> FastAPI:
    app = FastAPI()
    app.include_router(add)
    return app


def test_the_census_fails_a_gated_and_a_members_route_whose_service_records_no_act() -> None:
    router = APIRouter()

    @router.post("/lamps/{name}", dependencies=[_CONFIG_EDIT])
    @inject_sync
    def light(name: str, service: FromDishka[_LampService]) -> None:
        service.light(name)

    @router.put("/my/lamp")
    @inject_sync
    def light_mine(identity: Annotated[ResolvedIdentity, Depends(member())], service: FromDishka[_LampService]) -> None:
        def lit() -> None:
            service.light(identity.username)

        lit()

    assert breaches(_seeded(router)) == [
        "POST /lamps/{name} records no act: it writes through _IWriteLamps.light",
        "PUT /my/lamp records no act: it writes through _IWriteLamps.light",
    ]


def test_the_census_fails_a_route_that_writes_beside_a_port_every_class_would_fit() -> None:
    """A name read on such a port is no path to the act recorders of services the route never calls."""
    router = APIRouter()

    @router.post("/lamps/{name}", dependencies=[_CONFIG_EDIT])
    @inject_sync
    def light(name: str, service: FromDishka[_LampService]) -> None:
        service.light_after_a_read(name)

    assert breaches(_seeded(router)) == ["POST /lamps/{name} records no act: it writes through _IWriteLamps.light"]


def test_the_census_fails_a_get_and_a_write_opened_on_the_store_itself() -> None:
    router = APIRouter()

    @router.get("/lamps/{name}", dependencies=[_CONFIG_EDIT])
    @inject_sync
    def light(name: str, service: FromDishka[_LampService]) -> None:
        service.light(name)

    @router.post("/rows", dependencies=[_CONFIG_EDIT])
    @inject_sync
    def light_row(rows: FromDishka[_LampRows]) -> None:
        rows.light()

    assert breaches(_seeded(router)) == [
        "GET /lamps/{name} records no act: it writes through _IWriteLamps.light",
        "POST /rows records no act: it writes through HubStoreConnections.write",
    ]


def test_the_census_passes_a_route_that_records_reads_or_is_under_no_tenant_gate() -> None:
    router = APIRouter()

    @router.post("/lamps/{name}/recorded", dependencies=[_CONFIG_EDIT])
    @inject_sync
    def recorded(name: str, act: Act, by: Principal, service: FromDishka[_LampService]) -> None:
        service.light_for(name, act, by=by)

    @router.post("/lamps/searches", dependencies=[_CONFIG_EDIT])
    @inject_sync
    def search(lamps: FromDishka[_IReadLamps]) -> list[str]:
        return lamps.lit()

    @router.post("/ungated")
    @inject_sync
    def ungated(service: FromDishka[_LampService]) -> None:
        service.light("hall")

    assert breaches(_seeded(router)) == []


def test_automatic_delivery_cannot_answer_for_a_sweep_pass() -> None:
    reached = reached_by(FindingExitService.deliver)
    assert reached.writes
    assert not reached.acts


def test_the_census_fails_a_get_that_applies_configuration_without_an_act() -> None:
    router = APIRouter()

    @router.get("/apply", dependencies=[_CONFIG_EDIT])
    @inject_sync
    def apply(writer: FromDishka[IConfigApplyWriter], transactions: FromDishka[IHubTransactions]) -> None:
        with transactions.begin() as unit:
            writer.apply([], transaction=unit.lock_set())

    assert any("IConfigApplyWriter.apply" in breach for breach in breaches(_seeded(router)))


def test_the_census_does_not_credit_an_uncalled_recorder_or_wrapper() -> None:
    router = APIRouter()

    @router.post("/direct", dependencies=[_CONFIG_EDIT])
    @inject_sync
    def direct(service: FromDishka[_LampService], acts: FromDishka[IWriteActRepository]) -> None:
        service.light("hall")
        _unused = acts.record

    @router.post("/wrapped", dependencies=[_CONFIG_EDIT])
    @inject_sync
    def wrapped(service: FromDishka[_LampService]) -> None:
        service.light_without_recording("hall")

    assert breaches(_seeded(router)) == [
        "POST /direct records no act: it writes through _IWriteLamps.light",
        "POST /wrapped records no act: it writes through _IWriteLamps.light",
    ]


def _ignore(callback: Callable[[], None]) -> None:
    def unused() -> None:
        callback()

    _ = unused


def _noop() -> None:
    pass


def _replace(callback: Callable[[], None]) -> None:
    callback = _noop
    callback()


def _invoke(*, callback: Callable[[], None]) -> None:
    original = callback
    callback = _noop
    original()


def _recorder(acts: IWriteActRepository, act: Act, locked: LockedTransaction) -> Callable[[], None]:
    def record() -> None:
        acts.record(act, transaction=locked)

    return record


def test_a_callback_only_answers_for_the_write_when_invoked() -> None:
    router = APIRouter()

    @router.post("/callbacks", dependencies=[_CONFIG_EDIT])
    @inject_sync
    def ignored(
        service: FromDishka[_LampService],
        acts: FromDishka[IWriteActRepository],
        act: Act,
        locked: FromDishka[LockedTransaction],
    ) -> None:
        service.light("hall")
        _ignore(_recorder(acts, act, locked))
        _ignore(lambda: acts.record(act, transaction=locked))
        _replace(_recorder(acts, act, locked))

    @router.post("/invoked", dependencies=[_CONFIG_EDIT])
    @inject_sync
    def invoked(
        service: FromDishka[_LampService],
        acts: FromDishka[IWriteActRepository],
        act: Act,
        locked: FromDishka[LockedTransaction],
    ) -> None:
        service.light("hall")
        _invoke(callback=_recorder(acts, act, locked))

    assert breaches(_seeded(router)) == ["POST /callbacks records no act: it writes through _IWriteLamps.light"]

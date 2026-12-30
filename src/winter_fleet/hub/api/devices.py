"""RFC 8628 machine endpoints and same-origin browser decisions."""

from functools import partial
from typing import Annotated, Any
from urllib.parse import parse_qsl, urlsplit

from dishka.integrations.fastapi import FromDishka, inject_sync
from fastapi import APIRouter, Depends, Request, Response
from fastapi.responses import JSONResponse
from pydantic import AnyHttpUrl

from winter_fleet.foundation.forwarded import TrustedProxies
from winter_fleet.foundation.instants import iso_utc
from winter_fleet.foundation.origin import Origin
from winter_fleet.hub.api import problems
from winter_fleet.hub.api.auth_session import SESSION_COOKIE_NAME, resolve_identity
from winter_fleet.hub.api.flag_guard import flag_guard
from winter_fleet.hub.api.grant_problems import grant_refused
from winter_fleet.hub.api.keys import key_choice, key_refused, key_views, signed_in
from winter_fleet.hub.api.problem_exceptions import ProblemHTTPException
from winter_fleet.hub.api.request_config import request_config
from winter_fleet.hub.auth.device_request import (
    INTERVAL,
    AlreadyDecided,
    DeviceGrant,
    KeyGrant,
    NoSuchCode,
    PollError,
    SessionGrant,
)
from winter_fleet.hub.auth.devices import LIFETIME, Devices, Limited
from winter_fleet.hub.auth.key_management import KeyMissing, KeyRefused
from winter_fleet.hub.auth.service import AuthService
from winter_fleet.hub.auth.sessions import IReadSessionRepository
from winter_fleet.hub.auth.users import IReadUserRepository
from winter_fleet.hub.config import HubConfig
from winter_fleet.hub.tenancy import TenantId
from winter_fleet.wire import devices as wire

router = APIRouter(prefix="/api/auth/device", tags=["auth"], **flag_guard("access-keys", declared_problem=True))
router.dependencies.append(Depends(signed_in))
_Config = Annotated[HubConfig, Depends(request_config)]
_NO_STORE = {"Cache-Control": "no-store"}
_FORM = "application/x-www-form-urlencoded"


def _body(*fields: str) -> dict[str, Any]:
    schema = {"type": "object", "required": list(fields), "properties": {key: {"type": "string"} for key in fields}}
    return {"requestBody": {"required": True, "content": {_FORM: {"schema": schema}}}}


async def _form(request: Request) -> dict[str, str]:
    if request.headers.get("content-type", "").split(";")[0].strip().lower() != _FORM:
        return {}
    try:
        pairs = parse_qsl((await request.body()).decode(), keep_blank_values=True, errors="strict", max_num_fields=32)
    except ValueError:
        return {}
    fields = dict(pairs)
    return fields if len(fields) == len(pairs) else {}


_Fields = Annotated[dict[str, str], Depends(_form)]


def _error(error: str, description: str | None = None, *, status: int = 400) -> JSONResponse:
    body = wire.DeviceError(error=error, error_description=description)
    return JSONResponse(body.model_dump(), status_code=status, headers=_NO_STORE)


def _base(request: Request, config: HubConfig) -> str:
    return config.public_address or str(request.base_url).rstrip("/")


@router.post(
    "/code",
    response_model=wire.DeviceCode,
    openapi_extra=_body("client_id", "machine_name"),
    responses={400: {"model": wire.DeviceError}, 429: {"model": wire.DeviceError}},
)
@inject_sync
def request_code(
    request: Request,
    response: Response,
    fields: _Fields,
    config: _Config,
    proxies: FromDishka[TrustedProxies],
    devices: FromDishka[Devices],
) -> wire.DeviceCode | JSONResponse:
    name = fields.get("machine_name", "")
    if not fields.get("client_id") or not 1 <= len(name) <= 64 or not name.isprintable():
        return _error("invalid_request")
    if fields["client_id"] != "winter-cli":
        return _error("invalid_client")
    try:
        device, user = devices.request(name, Origin(request, proxies).ip)
    except Limited:
        return _error("slow_down", status=429)
    response.headers.update(_NO_STORE)
    return wire.DeviceCode(
        device_code=device,
        user_code=user,
        verification_uri=f"{_base(request, config)}/activate",
        expires_in=LIFETIME,
        interval=INTERVAL,
    )


@router.post(
    "/token",
    response_model=wire.SessionToken | wire.DeviceKeyToken,
    openapi_extra=_body("client_id", "grant_type", "device_code"),
    responses={400: {"model": wire.DeviceError}},
)
@inject_sync
def device_token(
    response: Response, fields: _Fields, devices: FromDishka[Devices], users: FromDishka[IReadUserRepository]
) -> wire.SessionToken | wire.DeviceKeyToken | JSONResponse:
    if not all(fields.get(key) for key in ("client_id", "grant_type", "device_code")):
        return _error("invalid_request")
    if fields["client_id"] != "winter-cli":
        return _error("invalid_client")
    if fields["grant_type"] != "urn:ietf:params:oauth:grant-type:device_code":
        return _error("unsupported_grant_type")
    result = devices.poll(fields["device_code"])
    if isinstance(result, PollError):
        return _error(result.error, result.description)
    response.headers.update(_NO_STORE)
    response.headers["Pragma"] = "no-cache"
    if result.listing is None:
        return wire.SessionToken(access_token=result.token, token_type="Bearer", kind="session")
    assert result.tenant is not None
    return wire.DeviceKeyToken(
        access_token=result.token,
        token_type="Bearer",
        kind="key",
        key=key_views(result.listing, users)[0],
        tenant_id=result.tenant,
    )


def _foreign(*, instance: str) -> wire.DeviceOriginProblem:
    return wire.DeviceOriginProblem(
        type="urn:blizzard:problem:device-origin",
        title="Origin refused",
        detail="Same-origin request required.",
        status=403,
        instance=instance,
    )


def _limited(*, instance: str) -> wire.CodeEntryLimitProblem:
    return wire.CodeEntryLimitProblem(
        type="urn:blizzard:problem:code-entry-limit",
        title="Code entry limit",
        detail="Too many failed code entries.",
        status=429,
        instance=instance,
    )


def _origin(url: str) -> tuple[str, str | None, int | None]:
    """Use browser URL normalization for IDNA, IPv6 and default ports."""
    parsed = AnyHttpUrl(url)
    return parsed.scheme, parsed.host, parsed.port


def _same_origin(origins: list[str], base: str) -> bool:
    if len(origins) != 1:
        return False
    raw = origins[0]
    try:
        sent = urlsplit(raw)
        if not sent.hostname or any(c in sent.netloc for c in "@\\% ") or sent.netloc.endswith(":"):
            return False
        if raw.lower() != f"{sent.scheme}://{sent.netloc}".lower():
            return False
        return _origin(raw) == _origin(base)
    except ValueError:
        return False


@inject_sync
def _browser(
    request: Request, config: _Config, sessions: FromDishka[IReadSessionRepository], auth: FromDishka[AuthService]
) -> str:
    refused = ProblemHTTPException(partial(problems.authentication_required_problem, detail="Session cookie required."))
    if not request.cookies.get(SESSION_COOKIE_NAME) or "authorization" in request.headers:
        raise refused
    if not _same_origin(request.headers.getlist("origin"), _base(request, config)):
        raise ProblemHTTPException(_foreign)
    identity = resolve_identity(request, sessions, auth, config)
    if identity is None:
        raise refused
    return identity.user_id


_Person = Annotated[str, Depends(_browser)]


def _missing(*, instance: str) -> wire.NoSuchCodeProblem:
    return wire.NoSuchCodeProblem(
        type="urn:blizzard:problem:no-such-code",
        title="No such code",
        detail="No live request matches this code.",
        status=404,
        instance=instance,
    )


def _decided(*, instance: str) -> wire.AlreadyDecidedProblem:
    return wire.AlreadyDecidedProblem(
        type="urn:blizzard:problem:already-decided",
        title="Already decided",
        detail="This request was already decided.",
        status=409,
        instance=instance,
    )


@router.post("/lookups", responses={429: {"description": "Too many failed code entries."}})
@inject_sync
def lookup_device(
    request: Request,
    body: wire.DeviceLookup,
    person: _Person,
    devices: FromDishka[Devices],
    proxies: FromDishka[TrustedProxies],
) -> wire.PendingDevice:
    try:
        row = devices.lookup(body.user_code, person, Origin(request, proxies).ip)
    except Limited as exc:
        raise ProblemHTTPException(_limited) from exc
    except NoSuchCode as exc:
        raise ProblemHTTPException(_missing) from exc
    return wire.PendingDevice(
        request_id=row.request_id,
        machine_name=row.machine_name,
        address=row.address,
        asked_at=iso_utc(row.asked_at),
        expires_at=iso_utc(row.expires_at),
    )


def _grant(body: wire.DeviceApproval) -> DeviceGrant:
    grant = body.grant
    if isinstance(grant, wire.SessionGrant):
        return SessionGrant()
    key = grant.key
    return KeyGrant(TenantId(grant.tenant_id), key.name, key_choice(key.acts_as), key.expires_in_days, key.replaces)


def _decide(devices: Devices, request_id: str, person: str, body: wire.DeviceApproval | None) -> Response:
    try:
        devices.decide(request_id, person, _grant(body) if body else None)
    except NoSuchCode as exc:
        raise ProblemHTTPException(_missing) from exc
    except AlreadyDecided as exc:
        raise ProblemHTTPException(_decided) from exc
    except KeyMissing as exc:
        raise grant_refused(404, "Key or grant not found.") from exc
    except KeyRefused as exc:
        raise key_refused(exc) from exc
    return Response(status_code=204)


@router.post("/requests/{request_id}/approval", status_code=204)
@inject_sync
def approve_device(
    request_id: str, body: wire.DeviceApproval, person: _Person, devices: FromDishka[Devices]
) -> Response:
    return _decide(devices, request_id, person, body)


@router.post("/requests/{request_id}/denial", status_code=204)
@inject_sync
def deny_device(request_id: str, person: _Person, devices: FromDishka[Devices]) -> Response:
    return _decide(devices, request_id, person, None)

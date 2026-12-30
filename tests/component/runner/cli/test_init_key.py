"""Host registration with keys installed beside the operator's sign-in."""

from __future__ import annotations

import json
from collections.abc import Generator
from contextlib import contextmanager
from pathlib import Path

import pytest
from click.testing import CliRunner, Result

from tests.support.runner_init_fakes import FakeInitHub
from tests.support.session_store_fakes import InMemorySessionStore
from winter_fleet.cli.main import blizzard
from winter_fleet.foundation.operator_sessions.internal.key_file import KeyFile
from winter_fleet.runner.cli.runtime import InitCollaborators, InitHubClients
from winter_fleet.runner.hub.client import HostAddRefusalReason, HostAddRefused

_HUB = "http://hub.test:8421"


def _init(
    root: Path,
    hub: FakeInitHub,
    *,
    session: bool = False,
    named: str | None = None,
    tenants: tuple[str, ...] = ("ten_a",),
    tenant: str | None = None,
    lapsed: bool = False,
) -> Result:
    path = root / "keys.json"
    entries = {
        t: {"name": "build", "value": f"wfk_{t}", "key_id": "key_1", "expires_at": "2027-03-19T00:00:00Z"}
        for t in tenants
    }
    path.write_text(json.dumps({_HUB: entries}))

    @contextmanager
    def clients(url: str, runner: str, operator: str | None) -> Generator[InitHubClients]:
        if lapsed and operator == "session":
            hub.admin.host_refusal = HostAddRefused(
                "401", reason=HostAddRefusalReason.SIGN_IN_REQUIRED, detail="sign in"
            )
        with hub.clients(url, runner, operator) as pair:
            try:
                yield pair
            finally:
                if lapsed:
                    hub.admin.host_refusal = None

    sessions = InMemorySessionStore({_HUB: "session"} if session else {})
    args = ["runner", "init", str(root / "runner"), "--hub", _HUB]
    if tenant:
        args.extend(["--tenant", tenant])
    return CliRunner().invoke(
        blizzard,
        args,
        env={"WH_KEY": named},
        obj=InitCollaborators(clients, hub.host_clients, sessions, keys=KeyFile(path)),
    )


@pytest.mark.parametrize(("named", "expected"), [(None, "session"), ("build", "wfk_ten_a")])
def test_session_wins_unless_key_named(
    tmp_path: Path, fake_init_hub: FakeInitHub, named: str | None, expected: str
) -> None:
    result = _init(tmp_path, fake_init_hub, session=True, named=named)
    assert result.exit_code == 0, result.output
    assert fake_init_hub.calls[0].operator_token == expected


@pytest.mark.parametrize("named", ["missing", "wfk_secret"])
def test_bad_selector_never_uses_session(tmp_path: Path, fake_init_hub: FakeInitHub, named: str) -> None:
    result = _init(tmp_path, fake_init_hub, session=True, named=named)
    assert result.exit_code == 2, result.output
    assert "WH_KEY" in result.output and "wfk_secret" not in result.output
    assert not fake_init_hub.calls


def test_choose_tenant_before_contacting_hub(tmp_path: Path, fake_init_hub: FakeInitHub) -> None:
    tenants = ("ten_a", "ten_b")
    result = _init(tmp_path, fake_init_hub, tenants=tenants)
    assert result.exit_code == 2, result.output
    assert all(t in result.output for t in (*tenants, "--tenant"))
    assert not fake_init_hub.calls
    result = _init(tmp_path, fake_init_hub, tenants=tenants, tenant="ten_b")
    assert result.exit_code == 0, result.output
    assert fake_init_hub.calls[0].operator_token == "wfk_ten_b"
    assert list(fake_init_hub.admin.host_tenants.values()) == ["ten_b"]
    result = _init(tmp_path, fake_init_hub, tenants=tenants)
    assert result.exit_code == 0, result.output
    assert len(fake_init_hub.admin.hosts) == 1


def test_refused_key_names_verb_without_session_retry(tmp_path: Path, fake_init_hub: FakeInitHub) -> None:
    fake_init_hub.admin.host_refusal = HostAddRefused("403", reason=HostAddRefusalReason.FORBIDDEN, detail="denied")
    result = _init(tmp_path, fake_init_hub, session=True, named="build")
    assert result.exit_code == 1 and "runner:add" in result.output
    assert [c.operator_token for c in fake_init_hub.calls] == ["wfk_ten_a"]
    assert not fake_init_hub.admin.hosts


def test_lapsed_session_retries_with_installed_key(tmp_path: Path, fake_init_hub: FakeInitHub) -> None:
    result = _init(tmp_path, fake_init_hub, session=True, lapsed=True)
    assert result.exit_code == 0, result.output
    assert "sign-in lapsed; using key build" in result.stderr
    assert [c.operator_token for c in fake_init_hub.calls[:2]] == ["session", "wfk_ten_a"]


def test_unknown_key_names_the_key_and_does_not_offer_login(tmp_path: Path, fake_init_hub: FakeInitHub) -> None:
    fake_init_hub.admin.host_refusal = HostAddRefused(
        "401", reason=HostAddRefusalReason.UNKNOWN_CREDENTIAL, detail="unknown"
    )
    result = _init(tmp_path, fake_init_hub, session=True, named="build")
    assert result.exit_code == 1
    assert "the hub does not know key build" in result.stderr
    assert "login" not in result.output
    assert [c.operator_token for c in fake_init_hub.calls] == ["wfk_ten_a"]

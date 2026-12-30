"""Host registration with keys installed beside the operator's sign-in."""

from __future__ import annotations

import json
from collections.abc import Generator
from contextlib import contextmanager
from pathlib import Path

import pytest
from click.testing import CliRunner, Result

from tests.support.config_inputs import load_host_config
from tests.support.runner_init_fakes import FakeInitHub, FakeTokenIdentityReader
from tests.support.session_store_fakes import InMemorySessionStore
from winter_fleet.cli.main import blizzard
from winter_fleet.foundation.operator_sessions.internal.key_file import KeyFile
from winter_fleet.runner.cli.runtime import InitCollaborators, InitHubClients
from winter_fleet.runner.hub.client import HostAddRefusalReason, HostAddRefused, TokenIdentity
from winter_fleet.runner.runtime import sqlite_store_file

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
    key_name: str = "build",
    readd: bool = False,
) -> Result:
    path = root / "keys.json"
    entries = {
        t: {"name": key_name, "value": f"wfk_{t}", "key_id": "key_1", "expires_at": "2027-03-19T00:00:00Z"}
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
    if readd:
        args.append("--allow-readd")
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


@pytest.mark.parametrize("named", ["missing", "wfk_" + "A9z" * 16 + "0"])
def test_bad_selector_never_uses_session(tmp_path: Path, fake_init_hub: FakeInitHub, named: str) -> None:
    result = _init(tmp_path, fake_init_hub, session=True, named=named)
    assert result.exit_code == 2, result.output
    assert "WH_KEY" in result.output and named not in result.output
    if named.startswith("wfk_"):
        assert "never its value" in result.output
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


def test_prefixed_key_name_selects_installed_key(tmp_path: Path, fake_init_hub: FakeInitHub) -> None:
    result = _init(tmp_path, fake_init_hub, session=True, named="wfk_build-box", key_name="wfk_build-box")
    assert result.exit_code == 0, result.output
    assert fake_init_hub.calls[0].operator_token == "wfk_ten_a"


@pytest.mark.parametrize(("tenant", "expected"), [("ten_a", ()), ("ten_b", ("rn_init1",))])
def test_lapsed_session_adopts_only_in_fallback_tenant(
    tmp_path: Path, fake_init_hub: FakeInitHub, tenant: str, expected: tuple[str, ...]
) -> None:
    assert _init(tmp_path, fake_init_hub, tenants=(tenant,)).exit_code == 0
    (tmp_path / "runner" / ".env").unlink()
    fake_init_hub.identity = FakeTokenIdentityReader(TokenIdentity("rn_init1", "runner-local", tenant_id=tenant))
    result = _init(tmp_path, fake_init_hub, session=True, lapsed=True, tenants=("ten_b",))
    if tenant == "ten_b":
        assert result.exit_code == 0, result.output
    else:
        # The host joined, but the runner in ten_a cannot move under it.
        assert result.exit_code == 1, result.output
        assert "does not hold under this host" in result.output
    assert "registered host runner-local (hs_init2) in tenant ten_b" in result.output
    assert "sign-in lapsed" in result.stderr, result.output
    assert fake_init_hub.admin.adopted == [(), expected]


def test_invalid_selector_spares_store_and_is_ignored_for_known_host(
    tmp_path: Path, fake_init_hub: FakeInitHub
) -> None:
    assert _init(tmp_path, fake_init_hub).exit_code == 0
    root = tmp_path / "runner"
    store = sqlite_store_file(load_host_config(root).db_url)
    original = store.stat()
    kept = _init(tmp_path, fake_init_hub, named="missing", readd=True)
    assert kept.exit_code == 0, kept.output
    fake_init_hub.admin.hosts.clear()
    refused = _init(tmp_path, fake_init_hub, named="missing", readd=True)
    assert refused.exit_code == 2 and "WH_KEY" in refused.output, refused.output
    assert store.stat().st_ino == original.st_ino
    assert not fake_init_hub.admin.hosts

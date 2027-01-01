"""A ``[[runner]]``'s ``sentinels`` and ``sentinel_env``: what the host reads, refuses by name, and writes back."""

from __future__ import annotations

from pathlib import Path

import pytest

from tests.support.config_inputs import load_host_config
from tests.support.host_files import write_minimal_host
from tests.support.runner_settings import SnapshotSettingsStore
from winter_fleet.foundation.sentinels import SentinelServes
from winter_fleet.foundation.settings_record.vocabulary import Entry
from winter_fleet.runner.hub.sentinels import SentinelDeclaration
from winter_fleet.runner.settings_reader import RunnerSettingsReader

_EVERY_KIND = """agents = 2
sentinels = [
  { serves = "tenant", counts = true },
  { serves = "project", project = "docs" },
  { serves = "project", project = "web" },
  { serves = "all-projects" },
]
sentinel_env = ["ANTHROPIC_API_KEY"]
"""
_DECLARED = (
    SentinelDeclaration(SentinelServes.TENANT, counts=True),
    SentinelDeclaration(SentinelServes.PROJECT, "docs"),
    SentinelDeclaration(SentinelServes.PROJECT, "web"),
    SentinelDeclaration(SentinelServes.ALL_PROJECTS),
)


def test_each_kind_is_read_reported_and_survives_a_round_trip(tmp_path: Path) -> None:
    write_minimal_host(tmp_path, runner=_EVERY_KIND)
    host = load_host_config(tmp_path)
    config = host.runner_config()

    assert (config.sentinels, config.sentinel_env) == (_DECLARED, ("ANTHROPIC_API_KEY",))
    values = config.settings_values()
    assert values["sentinels"] == [
        {"serves": "tenant", "counts": True},
        {"serves": "project", "project": "docs", "counts": False},
        {"serves": "project", "project": "web", "counts": False},
        {"serves": "all-projects", "counts": False},
    ]
    assert values["sentinel_env"] == ["ANTHROPIC_API_KEY"]

    (tmp_path / "winter-host.toml").write_text(host.to_toml())
    written = load_host_config(tmp_path).runner_config()
    assert (written.sentinels, written.sentinel_env) == (config.sentinels, config.sentinel_env)


def test_an_entry_that_does_not_count_needs_no_agents(tmp_path: Path) -> None:
    write_minimal_host(tmp_path, runner='sentinels = [{ serves = "tenant" }]\n')

    config = load_host_config(tmp_path).runner_config()

    assert (config.agents, config.bindings) == (0, ())
    assert config.sentinels == (SentinelDeclaration(SentinelServes.TENANT),)


@pytest.mark.parametrize(
    ("entries", "key", "words"),
    [
        ([{"serves": "fleet"}], "sentinels", ("'fleet'", "tenant, project, all-projects")),
        ([{"counts": True}], "sentinels", ("'counts': True", "must set `serves`")),
        ([{"serves": "project"}], "sentinels", ("'project'", "must name the project")),
        ([{"serves": "project", "project": " "}], "sentinels", ("' '", "must name the project")),
        ([{"serves": "tenant", "project": "gates"}], "sentinels", ("'gates'", "names no project")),
        ([{"serves": "all-projects", "project": "a"}], "sentinels", ("'all-projects'", "names no project")),
        ([{"serves": "tenant", "counts": "yes"}], "sentinels", ("'yes'", "`counts` to true or false")),
        (
            [{"serves": "tenant"}, {"serves": "tenant", "counts": False}],
            "sentinels",
            ("'counts': False", "an earlier entry already does"),
        ),
        (
            [{"serves": "project", "project": "a"}, {"serves": "project", "project": " a "}],
            "sentinels",
            ("' a '", "an earlier entry already does"),
        ),
        ("tenant", "sentinels", ("must be a list", "'tenant'")),
        ([{"serves": "all-projects", "counts": True}], "agents", ("has no agents", '"all-projects"')),
    ],
)
def test_a_refused_entry_is_named_under_the_setting_to_fix(
    tmp_path: Path, entries: object, key: str, words: tuple[str, ...]
) -> None:
    write_minimal_host(tmp_path)
    host = load_host_config(tmp_path)
    reader = RunnerSettingsReader(host, host.runners[0], SnapshotSettingsStore())

    errors = reader.validate({"projects": Entry([]), "sentinels": Entry(entries)})

    assert set(errors) == {key}
    assert all(word in errors[key] for word in words), errors[key]


@pytest.mark.parametrize("value", ["TOKEN", ["TOKEN", ""], [1]])
def test_a_sentinel_env_that_is_no_list_of_names_is_refused(tmp_path: Path, value: object) -> None:
    write_minimal_host(tmp_path)
    host = load_host_config(tmp_path)
    reader = RunnerSettingsReader(host, host.runners[0], SnapshotSettingsStore())

    assert set(reader.validate({"projects": Entry([]), "sentinel_env": Entry(value)})) == {"sentinel_env"}

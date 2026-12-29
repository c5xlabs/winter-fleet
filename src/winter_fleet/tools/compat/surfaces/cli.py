"""The CLI surface: the command trees ``winter-fleet``, ``blizzard hub`` and ``blizzard runner`` commit as their golden.

Commands are keyed by full path; a group's ``aliases`` resolve to that group's ``get`` node, so a verb renamed to
``get`` with its old spelling kept as an alias is not a removal. Options are keyed by each spelling, arguments by
position, so renaming an argument's Python name is no break. A thing is deprecated when the baseline marks it, an
ancestor group, or the option or argument itself."""

from __future__ import annotations

from typing import Any

from winter_fleet.cli.get_group import GET_VERB
from winter_fleet.tools.compat.violation import Violation

SURFACE = "cli"


def _resolve(tree: dict[str, Any], name: str) -> dict[str, Any] | None:
    """The child of ``tree`` spelled ``name``, following a group's alias onto its ``get`` node."""
    children = tree.get("commands", {})
    if name in children:
        return children[name]
    if name in tree.get("aliases", []):
        return children.get(GET_VERB)
    return None


def _spellings(param: dict[str, Any]) -> set[str]:
    return {*param.get("opts", []), *param.get("secondary_opts", [])}


def _split(params: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    return (
        [p for p in params if p["kind"] == "option"],
        [p for p in params if p["kind"] == "argument"],
    )


def _type_changed(base: str | tuple[object, ...], head: str | tuple[object, ...]) -> bool:
    """Dropping native text choices preserves every old input if the rest of the parser shape is identical."""
    if isinstance(base, tuple) and isinstance(head, tuple):
        kind, flag, nargs, multiple, choices, minimum, maximum = base
        if kind == "text" and not flag and choices:
            return head != base and head != (kind, flag, nargs, multiple, None, minimum, maximum)
    return base != head


def _params(path: str, base: dict[str, Any], head: dict[str, Any], deprecated: bool) -> list[Violation]:
    findings: list[Violation] = []
    base_options, base_arguments = _split(base.get("params", []))
    head_options, head_arguments = _split(head.get("params", []))
    for option in base_options:
        marked = deprecated or bool(option.get("deprecated"))
        for spelling in sorted(_spellings(option)):
            match = next((h for h in head_options if spelling in _spellings(h)), None)
            where = f"{path} {spelling}"
            if match is None:
                findings.append(Violation(SURFACE, where, "option removed", marked))
                continue
            if _type_changed(option["type"], match["type"]):
                reason = f"option type changed from {option['type']} to {match['type']}"
                findings.append(Violation(SURFACE, where, reason, marked))
            if match["required"] and not option["required"]:
                findings.append(Violation(SURFACE, where, "option became required", marked))
    base_spellings = {s for o in base_options for s in _spellings(o)}
    for option in head_options:
        if option["required"] and not _spellings(option) & base_spellings:
            findings.append(Violation(SURFACE, f"{path} {sorted(_spellings(option))[0]}", "required option added"))
    for index, argument in enumerate(base_arguments, start=1):
        where = f"{path} <argument {index}>"
        marked = deprecated or bool(argument.get("deprecated"))
        if index > len(head_arguments):
            findings.append(Violation(SURFACE, where, "argument removed", marked))
            continue
        match = head_arguments[index - 1]
        if _type_changed(argument["type"], match["type"]):
            reason = f"argument type changed from {argument['type']} to {match['type']}"
            findings.append(Violation(SURFACE, where, reason, marked))
        if match["required"] and not argument["required"]:
            findings.append(Violation(SURFACE, where, "argument became required", marked))
    for index, argument in enumerate(head_arguments, start=1):
        if index > len(base_arguments) and argument["required"]:
            findings.append(Violation(SURFACE, f"{path} <argument {index}>", "required argument added"))
    return findings


def _walk(base: dict[str, Any], head: dict[str, Any], deprecated: bool) -> list[Violation]:
    path = base["path"]
    deprecated = deprecated or bool(base.get("deprecated"))
    findings = _params(path, base, head, deprecated)
    for name, child in base.get("commands", {}).items():
        target = _resolve(head, name)
        if target is None:
            marked = deprecated or bool(child.get("deprecated"))
            findings.append(Violation(SURFACE, child["path"], "command removed", marked))
            continue
        findings += _walk(child, target, deprecated)
    for alias in base.get("aliases", []):
        if _resolve(head, alias) is None:
            findings.append(Violation(SURFACE, f"{path} {alias}", "command alias removed", deprecated))
    return findings


def classify_cli(base: dict[str, Any], head: dict[str, Any]) -> list[Violation]:
    """A command or alias removed, an option or argument removed, retyped, or made required, a required one added."""
    return _walk(base, head, False)


def _native_tree(role: str, catalog: dict[str, Any]) -> dict[str, Any]:
    """Project the native parser's flat registrations onto the same tree as the Python contracts."""
    root: dict[str, Any] = {
        "path": f"winter {role}",
        "params": [
            {"kind": "option", "opts": spellings, "required": False, "type": "flag"}
            for spellings in catalog.get("options", {}).values()
        ],
    }
    # Releases before grouped help stored the leaves directly at the root.
    for path, command in catalog.get("commands", catalog).items():
        parent = root
        *groups, name = path.split()
        for group in groups:
            parent = parent.setdefault("commands", {}).setdefault(group, {"path": f"{parent['path']} {group}"})
        if name == GET_VERB:
            parent["aliases"] = command.get("aliases", [])
        params: list[dict[str, Any]] = []
        for p in command["params"]:
            # The flat grammar left the stdin-capable file parameters untyped.
            stdin_file = p["key"] == "body-file" or (path == "graph mint" and p["key"] == "path")
            default_kind = "file" if "commands" not in catalog and stdin_file else "text"
            params.append(
                {
                    "kind": "argument" if p.get("argument") else "option",
                    "opts": ["--" + p["key"], *p.get("aliases", [])],
                    "secondary_opts": p.get("secondary", []),
                    "required": p.get("required", False),
                    "deprecated": p.get("deprecated", False),
                    "type": (
                        p.get("kind", default_kind),
                        p.get("flag", False),
                        p.get("nargs", 1),
                        p.get("multiple", False),
                        p.get("choices"),
                        p.get("min"),
                        p.get("max"),
                    ),
                }
            )
        parent.setdefault("commands", {})[name] = {
            "path": f"winter {role} {path}",
            "params": params,
            "deprecated": command.get("deprecated", False),
        }
    return root


def classify_native(role: str, base: dict[str, Any], head: dict[str, Any]) -> list[Violation]:
    return classify_cli(_native_tree(role, base), _native_tree(role, head))


def legacy_local(parser: str) -> dict[str, Any] | None:
    """Releases embedding the local grammar predate its own document. Grouped help added the short flags."""
    if "const CONTEXT_GRAMMAR:" not in parser:
        return None
    commands: dict[str, Any] = {"context": {"params": [{"key": "topic", "argument": True}]}}
    options = {"help": ["--help"], "version": ["--version"]}
    if "const HELP_GRAMMAR:" in parser:
        commands["help"] = {"params": [{"key": "command", "argument": True, "nargs": -1}]}
        options["help"].append("-h")
        options["version"].append("-V")
    return {"commands": commands, "options": options}


def classify_local(base: dict[str, Any], head: dict[str, Any]) -> list[Violation]:
    return [finding for role in ("hub", "runner") for finding in classify_native(role, base, head)]

"""Which functions under ``src/winter_fleet`` write a row of the tables a census names, and whether each also calls the
one function such a write owes. A write names the table as the first argument of an ``insert`` call, or in SQL text
inserting into it. The migration tree is left out: its revisions write history, not live rows."""

from __future__ import annotations

import ast
import re
from collections.abc import Collection, Iterator
from dataclasses import dataclass
from pathlib import Path

#: The package root a census walks.
SOURCE_ROOT = Path(__file__).resolve().parents[2] / "src" / "winter_fleet"

_EXCLUDED = ("hub/store/migrations/",)
_INSERTS = ("insert", "insert_rows", "insert_from_select")
_SQL_WRITE = re.compile(r"\binsert\s+into\s+(\w+)", re.IGNORECASE)


@dataclass(frozen=True)
class TableWrite:
    """One function writing a census table: ``where`` is ``<module>:<qualified name>``, ``tables`` what it writes, and
    ``pays`` whether it calls the function it owes."""

    where: str
    tables: frozenset[str]
    pays: bool


def _name(node: ast.AST) -> str | None:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return node.attr
    return None


def _own_nodes(function: ast.AST) -> Iterator[ast.AST]:
    """``function``'s nodes, not descending into a nested function or class."""
    stack = list(ast.iter_child_nodes(function))
    while stack:
        node = stack.pop()
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef | ast.Lambda):
            continue
        yield node
        stack.extend(ast.iter_child_nodes(node))


def _written(node: ast.AST, tables: Collection[str]) -> set[str]:
    """Those of ``tables`` that ``node`` writes: an ``insert(<table>)`` call, or SQL text."""
    if isinstance(node, ast.Call) and _name(node.func) in _INSERTS and node.args:
        table = _name(node.args[0])
        return {table} if table is not None and table in tables else set()
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return {m.lower() for m in _SQL_WRITE.findall(node.value)} & set(tables)
    return set()


def writes_of(tree: ast.Module, module: str, *, tables: Collection[str], owes: str) -> list[TableWrite]:
    """Every function in ``tree`` (``module`` names it) writing one of ``tables``, with whether it calls ``owes``."""
    found: list[TableWrite] = []

    def visit(node: ast.AST, prefix: str) -> None:
        for child in ast.iter_child_nodes(node):
            if isinstance(child, ast.ClassDef):
                visit(child, f"{prefix}{child.name}.")
            elif isinstance(child, ast.FunctionDef | ast.AsyncFunctionDef):
                qualified = f"{prefix}{child.name}"
                nodes = list(_own_nodes(child))
                written = frozenset(t for n in nodes for t in _written(n, tables))
                if written:
                    pays = any(isinstance(n, ast.Call) and _name(n.func) == owes for n in nodes)
                    found.append(TableWrite(f"{module}:{qualified}", written, pays))
                visit(child, f"{qualified}.")

    visit(tree, "")
    return found


def census(*, tables: Collection[str], owes: str, root: Path = SOURCE_ROOT) -> list[TableWrite]:
    """Every write of ``tables`` under ``root``, outside the migration tree."""
    writes: list[TableWrite] = []
    for path in sorted(root.rglob("*.py")):
        module = path.relative_to(root).as_posix()
        if not module.startswith(_EXCLUDED):
            tree = ast.parse(path.read_text(encoding="utf-8"))
            writes.extend(writes_of(tree, module, tables=tables, owes=owes))
    return writes

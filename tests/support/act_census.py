"""The act census: what each gated route's own code reaches, read from the source.

A walk starts at a route's endpoint and follows calls and callbacks, resolving each name by the annotations
beside it: a parameter's, a field's, a constructor's, a return's. A call on a port goes on to each of the hub's classes
that fits it. The walk counts writes through IWrite ports, Writer ports, repository saves, direct transaction
connections and store writes. The event log describes what happened without changing a caller's record. The act
repository and identity transaction record what a caller did.

The walk takes every branch and follows callbacks at calls of their parameters. A reachable recorder
can mask a missing call elsewhere. Dynamic dispatch, untyped parameters, stored callbacks and unconventional ports
can hide writes. Component tests check which acts actually land.
``tests/unit/hub/api/test_act_census.py`` is its only reader."""

from __future__ import annotations

import ast
import inspect
import sys
from collections.abc import Callable, Iterable, Iterator, Mapping
from dataclasses import dataclass, field
from functools import cache, cached_property, partial
from importlib import import_module
from types import FunctionType, ModuleType
from typing import Any, cast, get_args

from fastapi import FastAPI
from fastapi.dependencies.models import Dependant
from starlette.concurrency import run_in_threadpool

from tests.support.route_classes import api_routes
from winter_fleet.hub.api.access import gate_of
from winter_fleet.hub.auth.identity_transaction import IdentityWrites
from winter_fleet.hub.domain.accountability.ports import IWriteActRepository
from winter_fleet.hub.store.errors import HubStoreConnections
from winter_fleet.hub.store.identity_acts import move_work
from winter_fleet.hub.store.transactions import connection_for, connection_in

#: The package whose code a walk follows; anything else is opaque to it.
_PACKAGE = "winter_fleet"
#: The port of the hub's event log.
_EVENT_LOG = "IWriteChunkEventsRepository"


@dataclass(frozen=True)
class _Instance:
    """A value of ``cls``, or a container of them."""

    cls: type


@dataclass(frozen=True)
class _Class:
    cls: type


@dataclass(frozen=True)
class _Function:
    function: FunctionType

    @property
    def plain(self) -> FunctionType:
        """The function itself, which a type checker takes a read of the field to bind."""
        return cast(FunctionType, self.function)


@dataclass(frozen=True)
class _Recorder:
    name: str


@dataclass(eq=False)
class _Closure:
    """A nested function or lambda. Defining it does not execute its body."""

    body: _Direct


#: An ast.arg identifies the incoming value even when the local name is rebound or shadowed.
type _Atom = ast.arg | _Closure | _Recorder | _Instance | _Class | _Function | ModuleType
#: What an expression may stand for: a union, or a container's elements, is every member at once.
type _Value = frozenset[_Atom]

_NOTHING: _Value = frozenset()


@dataclass
class Reached:
    """What one walk reached: the writes and the acts, each as ``<port>.<method>``."""

    writes: set[str] = field(default_factory=set[str])
    acts: set[str] = field(default_factory=set[str])


@dataclass(frozen=True)
class RouteActs:
    """One gated route, and what it reaches."""

    route: str
    reached: Reached

    @property
    def unanswered(self) -> bool:
        """Whether the route changes something and records no act."""
        return bool(self.reached.writes) and not self.reached.acts


def census(app: FastAPI) -> list[RouteActs]:
    """Every route of ``app`` under a gate or ``member()``, whatever its method, with what it reaches."""
    return [
        RouteActs(f"{method} {route.path}", reached_by(route.endpoint))
        for route in api_routes(app)
        if any(gate_of(call) is not None for call in _calls(route.dependant))
        for method in sorted(route.methods or ())
    ]


def breaches(app: FastAPI) -> list[str]:
    """Each gated route of ``app`` that changes something and whose service records no act."""
    return [
        f"{each.route} records no act: it writes through {', '.join(sorted(each.reached.writes))}"
        for each in census(app)
        if each.unanswered
    ]


def reached_by(endpoint: Callable[..., Any]) -> Reached:
    """What ``endpoint``, beneath the container's and any other wrapper, reaches."""
    original = getattr(endpoint, "__dishka_orig_func__", None) or inspect.unwrap(endpoint)
    return _reached(cast(FunctionType, original))


def _calls(dependant: Dependant) -> Iterator[object]:
    yield dependant.call
    for child in dependant.dependencies:
        yield from _calls(child)


def _reached(start: FunctionType) -> Reached:
    reached, seen, waiting = Reached(), {start}, [start]
    while waiting:
        found = _direct(waiting.pop())
        reached.writes |= found.writes
        reached.acts |= found.acts
        fresh = found.functions - seen
        seen |= fresh
        waiting.extend(fresh)
    return reached


@dataclass
class _Direct:
    """What one function's own body names."""

    writes: set[str] = field(default_factory=set[str])
    acts: set[str] = field(default_factory=set[str])
    functions: set[FunctionType] = field(default_factory=set[FunctionType])
    returned: _Value = _NOTHING
    called: set[ast.arg] = field(default_factory=set[ast.arg])


# Callback arguments and factories can lead back to a function still being read.
_READING: set[FunctionType] = set()


@cache
def _direct(function: FunctionType) -> _Direct:
    found = _Direct()
    node = _definition(function)
    if function is connection_for:
        found.writes.add(function.__name__)
    elif node is not None and function is not connection_in:
        # connection_in borrows for reads too; only its caller knows the write flag.
        _READING.add(function)
        try:
            _Body(function, found).run(node)
        finally:
            _READING.remove(function)
    return found


def _callbacks(function: FunctionType) -> set[int | str]:
    """Argument slots invoked by this function, by keyword or bound position."""
    if function is run_in_threadpool:
        return {0}
    node = _definition(function)
    if node is None or function in _READING:
        return set()
    called = _direct(function).called
    positional = [*node.args.posonlyargs, *node.args.args]
    if positional and positional[0].arg in ("self", "cls"):
        positional = positional[1:]
    slots: set[int | str] = {a.arg for a in (*positional, *node.args.kwonlyargs) if a in called}
    slots.update(i for i, a in enumerate(positional) if a in called)
    return slots


def _asks_to_write(keywords: Iterable[ast.keyword]) -> bool:
    """Whether a call of ``connection_in`` may open a write: it passes ``write`` as anything but ``False``."""
    return any(
        each.arg == "write" and not (isinstance(each.value, ast.Constant) and each.value.value is False)
        for each in keywords
    )


type _Definition = ast.FunctionDef | ast.AsyncFunctionDef


@cache
def _tree(module: ModuleType) -> ast.Module:
    file = getattr(module, "__file__", None)
    if file is None:
        return ast.Module(body=[], type_ignores=[])
    with open(file, encoding="utf-8") as source:
        return ast.parse(source.read())


@cache
def _definitions(module: ModuleType) -> Mapping[int, _Definition]:
    """``module``'s functions by the line their code object starts on, the first decorator's when there is one."""
    return {
        min([node.lineno, *(each.lineno for each in node.decorator_list)]): node
        for node in ast.walk(_tree(module))
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef)
    }


@cache
def _class_definitions(module: ModuleType) -> Mapping[str, ast.ClassDef]:
    return {node.name: node for node in ast.walk(_tree(module)) if isinstance(node, ast.ClassDef)}


def _definition(function: FunctionType) -> _Definition | None:
    module = sys.modules.get(function.__module__)
    return None if module is None else _definitions(module).get(function.__code__.co_firstlineno)


@cache
def _typing_only(module: ModuleType) -> Mapping[str, object]:
    """The names ``module`` imports for its annotations alone, beneath ``if TYPE_CHECKING``."""
    names: dict[str, object] = {}
    for guard in _tree(module).body:
        if isinstance(guard, ast.If) and isinstance(guard.test, ast.Name) and guard.test.id == "TYPE_CHECKING":
            for each in guard.body:
                if isinstance(each, ast.ImportFrom) and (each.module or "").startswith(_PACKAGE):
                    source = import_module(str(each.module))
                    names |= {a.asname or a.name: getattr(source, a.name, None) for a in each.names}
    return names


def _named(module: ModuleType, name: str) -> object:
    found = vars(module).get(name)
    return found if found is not None else _typing_only(module).get(name)


def _ours(cls: type) -> bool:
    return cls.__module__.split(".")[0] in (_PACKAGE, "tests")


def _of_hint(hint: object) -> _Value:
    """The classes an evaluated annotation names, through its containers, unions, markers and aliases."""
    if isinstance(hint, type) and not get_args(hint):
        return frozenset({_Instance(hint)}) if _ours(hint) else _NOTHING
    try:
        alias = getattr(hint, "__value__", None)
    except NameError:  # an alias over a name imported for annotations alone
        return _NOTHING
    if alias is not None:
        return _of_hint(alias)
    return _union(_of_hint(each) for each in get_args(hint))


def _of_annotation(node: ast.expr | None, module: ModuleType) -> _Value:
    """The classes a written annotation names, read in ``module``. A callable's is what it returns."""
    match node:
        case ast.Constant(value=str(text)):
            return _of_annotation(ast.parse(text, mode="eval").body, module)
        case ast.Name(id=name):
            return _of_hint(_named(module, name))
        case ast.Attribute(value=ast.Name(id=owner), attr=name):
            return _of_hint(getattr(_named(module, owner), name, None))
        case ast.BinOp(left=left, right=right):
            return _of_annotation(left, module) | _of_annotation(right, module)
        case ast.Subscript(value=ast.Name(id="Callable"), slice=ast.Tuple(elts=[_, returned])):
            return _of_annotation(returned, module)
        case ast.Subscript(value=generic, slice=inner):
            return _of_annotation(generic, module) | _of_annotation(inner, module)
        case ast.Tuple(elts=each) | ast.List(elts=each):
            return _union(_of_annotation(one, module) for one in each)
        case _:
            return _NOTHING


def _of_object(value: object) -> _Value:
    """What a module's own global stands for: a class, a function, a module, a table of them, or one of our records."""
    value = value.func if isinstance(value, partial) else value
    if isinstance(value, type):
        return frozenset({_Class(value)}) if _ours(value) else _NOTHING
    if isinstance(value, ModuleType):
        return frozenset({value})
    if isinstance(value, FunctionType):
        original = inspect.unwrap(value)
        return (
            frozenset({_Function(original)})
            if original is run_in_threadpool or original.__module__.startswith((_PACKAGE, "tests"))
            else _NOTHING
        )
    if isinstance(value, Mapping):
        return _union(_of_object(each) for each in cast(Mapping[object, object], value).values())
    if isinstance(value, tuple | list | frozenset | set):
        return _union(_of_object(each) for each in cast(Iterable[object], value))
    return frozenset({_Instance(type(value))}) if _ours(type(value)) else _NOTHING


def _union(values: Iterable[_Value]) -> _Value:
    return _NOTHING.union(*values)


def _overriding(cls: type, name: str) -> Iterator[type]:
    """``cls``'s subclasses that define ``name`` themselves: a call on ``cls`` may land on any of them."""
    for child in cls.__subclasses__():
        if name in vars(child):
            yield child
        yield from _overriding(child, name)


def _is_port(cls: type) -> bool:
    return bool(getattr(cls, "_is_protocol", False))


def _port_methods(port: type) -> frozenset[str]:
    return frozenset(cast(Iterable[str], getattr(port, "__protocol_attrs__", ())))


def _parameters(member: object) -> tuple[str, ...] | None:
    return tuple(inspect.signature(member).parameters) if isinstance(member, FunctionType) else None


@cache
def _hub_classes() -> tuple[type, ...]:
    """Every class of the hub's own that is no port, in the modules a built app has loaded."""
    return tuple(
        value
        for name, module in sorted(sys.modules.items())
        if name.startswith(f"{_PACKAGE}.hub.")
        for value in vars(module).values()
        if isinstance(value, type) and value.__module__ == name and not _is_port(value)
    )


@cache
def _fitting(port: type) -> tuple[type, ...]:
    """The hub's classes that fit ``port``: each of its methods, by name and parameters, and each of its fields, by
    name. A store port, or one opening a unit of work, has none here, as the walk ends at it. Nor has a port that
    declares nothing, which every class would fit: a walk through it would reach acts its route never comes near."""
    if not _is_port(port) or port.__name__.startswith(("IRead", "IWrite")) or port.__name__.endswith("Transactions"):
        return ()
    members = {name: _parameters(getattr(port, name, None)) for name in _port_methods(port)}
    if not members:
        return ()
    return tuple(cls for cls in _hub_classes() if all(_offers(cls, name, wanted) for name, wanted in members.items()))


def _offers(cls: type, name: str, wanted: tuple[str, ...] | None) -> bool:
    """Whether ``cls`` has the method ``name`` taking ``wanted``, or, when ``wanted`` is ``None``, the field."""
    if wanted is not None:
        return _parameters(inspect.getattr_static(cls, name, None)) == wanted
    return hasattr(cls, name) or name in _assigned(cls)


_ASSIGNED: dict[type, dict[str, _Value]] = {}


def _assigned(cls: type) -> Mapping[str, _Value]:
    """What each attribute of ``cls`` holds: a declared field by its annotation, and one its constructor sets by the
    value it is set to. A constructor reading an attribute of its own sees the ones set so far."""
    if cls in _ASSIGNED:
        return _ASSIGNED[cls]
    held = _ASSIGNED.setdefault(cls, {})
    for owner in reversed(cls.__mro__):
        module = sys.modules.get(owner.__module__)
        if module is None or not _ours(owner):
            continue
        declared = _class_definitions(module).get(owner.__name__)
        for each in declared.body if declared is not None else ():
            if isinstance(each, ast.AnnAssign) and isinstance(each.target, ast.Name):
                held[each.target.id] = _of_annotation(each.annotation, module)
        constructor = vars(owner).get("__init__")
        node = _definition(constructor) if isinstance(constructor, FunctionType) else None
        if isinstance(constructor, FunctionType) and node is not None:
            _Body(constructor, _Direct(), on_self=held).run(node)
    return held


class _Body:
    """One function's body, each statement read once in order: what its names stand for, and what they reach."""

    def __init__(self, function: FunctionType, found: _Direct, *, on_self: dict[str, _Value] | None = None) -> None:
        self._module = sys.modules[function.__module__]
        self._found = found
        self._names: dict[str, _Value] = {}
        self._owner = self._class_of(function)
        #: Where a constructor's own assignments land.
        self._on_self: dict[str, _Value] = {} if on_self is None else on_self
        for name, cell in zip(function.__code__.co_freevars, function.__closure__ or (), strict=False):
            try:
                self._names[name] = _of_object(cell.cell_contents)
            except ValueError:
                continue

    def _class_of(self, function: FunctionType) -> type | None:
        found: object = self._module
        for part in function.__qualname__.split(".")[:-1]:
            found = getattr(found, part, None)
        return found if isinstance(found, type) else None

    def run(self, node: _Definition) -> None:
        self._parameters(node.args)
        first = next(iter([*node.args.posonlyargs, *node.args.args]), None)
        if self._owner is not None and first is not None and first.arg in ("self", "cls"):
            atom = _Instance(self._owner) if first.arg == "self" else _Class(self._owner)
            self._names[first.arg] = frozenset({atom})
        self._block(node.body)

    def _parameters(self, arguments: ast.arguments) -> None:
        for each in (*arguments.posonlyargs, *arguments.args, *arguments.kwonlyargs):
            self._names[each.arg] = _of_annotation(each.annotation, self._module) | frozenset({each})

    def _block(self, statements: Iterable[ast.stmt]) -> None:
        for each in statements:
            self._statement(each)

    def _statement(self, node: ast.stmt) -> None:
        match node:
            case ast.FunctionDef() | ast.AsyncFunctionDef():
                self._names[node.name] = self._closure(node)
            case ast.Return(value=ast.expr() as returned):
                self._found.returned |= self._value(returned)
            case ast.Assign(targets=targets, value=value):
                held = self._value(value)
                for target in targets:
                    self._bind(target, held)
            case ast.AnnAssign(target=target, annotation=annotation, value=value):
                held = _NOTHING if value is None else self._value(value)
                self._bind(target, _of_annotation(annotation, self._module) | held)
            case ast.For(target=target, iter=each) | ast.AsyncFor(target=target, iter=each):
                self._bind(target, self._value(each))
                self._block([*node.body, *node.orelse])
            case ast.With(items=items) | ast.AsyncWith(items=items):
                for item in items:
                    held = self._value(item.context_expr)
                    if item.optional_vars is not None:
                        self._bind(item.optional_vars, held)
                self._block(node.body)
            case ast.ImportFrom(module=str(source), names=names) if source.startswith(_PACKAGE):
                module = import_module(source)
                for each in names:
                    self._names[each.asname or each.name] = _of_object(getattr(module, each.name, None))
            case _:
                self._children(node)

    def _children(self, node: ast.AST) -> _Value:
        """Read whatever ``node`` holds; its value is every part's."""
        held: _Value = _NOTHING
        for child in ast.iter_child_nodes(node):
            if isinstance(child, ast.stmt):
                self._statement(child)
            elif isinstance(child, ast.expr):
                held |= self._value(child)
            else:
                held |= self._children(child)
        return held

    def _bind(self, target: ast.expr, value: _Value) -> None:
        match target:
            case ast.Name(id=name):
                self._names[name] = value
            case ast.Tuple(elts=each) | ast.List(elts=each):
                for one in each:
                    self._bind(one, value)
            case ast.Starred(value=inner):
                self._bind(inner, value)
            case ast.Attribute(value=ast.Name(id="self"), attr=name):
                self._on_self[name] = value
            case _:
                self._value(target)

    def _closure(self, node: _Definition | ast.Lambda) -> _Value:
        outer, names = self._found, self._names
        self._found, self._names = _Direct(), dict(names)
        self._parameters(node.args)
        if isinstance(node, ast.Lambda):
            self._found.returned = self._value(node.body)
        else:
            self._block(node.body)
        closure = _Closure(self._found)
        self._found, self._names = outer, names
        return frozenset({closure})

    def _invoke_callbacks(self, callee: _Value, supplied: Mapping[int | str, _Value]) -> None:
        for target in callee:
            if isinstance(target, _Function):
                for slot in _callbacks(target.plain):
                    for callback in supplied.get(slot, _NOTHING):
                        if isinstance(callback, _Closure | _Recorder | _Function):
                            self._result(callback)

    def _value(self, node: ast.expr) -> _Value:
        match node:
            case ast.Name(id=name):
                return self._global(name) if name not in self._names else self._names[name]
            case ast.Attribute(value=owner, attr=name):
                return _union(self._attribute(atom, name) for atom in self._value(owner))
            case ast.Call(func=called, args=arguments, keywords=keywords):
                callee = self._value(called)
                supplied: dict[int | str, _Value] = {i: self._value(arg) for i, arg in enumerate(arguments)}
                for keyword in keywords:
                    supplied[keyword.arg or "**"] = self._value(keyword.value)
                given = _union(supplied.values())
                if any(isinstance(value, _Closure | _Recorder | _Function) for value in given):
                    self._invoke_callbacks(callee, supplied)
                if frozenset({_Function(connection_in)}) & callee and _asks_to_write(keywords):
                    self._found.writes.add(connection_in.__name__)
                return _union(self._result(atom) for atom in callee) or given
            case ast.NamedExpr(target=target, value=value):
                held = self._value(value)
                self._bind(target, held)
                return held
            case ast.Lambda():
                return self._closure(node)
            case (
                ast.ListComp(generators=loops)
                | ast.SetComp(generators=loops)
                | ast.GeneratorExp(generators=loops)
                | ast.DictComp(generators=loops)
            ):
                for loop in loops:
                    self._bind(loop.target, self._value(loop.iter))
                    for test in loop.ifs:
                        self._value(test)
                parts = (node.key, node.value) if isinstance(node, ast.DictComp) else (node.elt,)
                return _union(self._value(each) for each in parts)
            case _:
                return self._children(node)

    def _global(self, name: str) -> _Value:
        return _of_object(_named(self._module, name))

    def _reach(self, value: _Value) -> None:
        self._found.functions.update(atom.plain for atom in value if isinstance(atom, _Function))

    def _attribute(self, atom: _Atom, name: str) -> _Value:
        if isinstance(atom, ModuleType):
            return _of_object(getattr(atom, name, None))
        if isinstance(atom, ast.arg | _Function | _Recorder | _Closure):
            return _NOTHING
        if atom.cls is IdentityWrites and name == "move_work":
            # Follow the callable field through its tenant-connection adapter to the per-subject act writes.
            return frozenset({_Function(move_work)})
        if (atom.cls is IdentityWrites and name == "record_act") or (
            atom.cls is IWriteActRepository and name == "record"
        ):
            return frozenset({_Recorder(f"{atom.cls.__name__}.{name}")})
        self._hit(atom.cls, name)
        found = _NOTHING
        for cls in (atom.cls, *_overriding(atom.cls, name), *_fitting(atom.cls)):
            found |= self._member(cls, name)
        # A name the class has not: a container's own method, whose elements the atom stands for.
        return found or (frozenset({atom}) if not hasattr(atom.cls, name) else _NOTHING)

    def _member(self, cls: type, name: str) -> _Value:
        held = cast(object, inspect.getattr_static(cls, name, None))
        if isinstance(held, staticmethod | classmethod):
            held = cast(object, getattr(cast(object, held), "__func__", None))
        if isinstance(held, property | cached_property):
            getter = held.fget if isinstance(held, property) else cast(object, held.func)
            if not isinstance(getter, FunctionType):
                return _NOTHING
            return self._result(_Function(getter))
        if isinstance(held, FunctionType):
            return frozenset({_Function(inspect.unwrap(held))})
        return _assigned(cls).get(name, _NOTHING)

    def _hit(self, cls: type, name: str) -> None:
        """Count ``name`` on ``cls`` when it is a write port's own method or a store transaction opened to write."""
        declaring = next((each.__name__ for each in cls.__mro__ if name in vars(each)), "")
        writer = _is_port(cls) and (
            declaring.endswith("Writer") or (declaring.endswith("Repository") and name == "save")
        )
        opens = issubclass(cls, HubStoreConnections) and name == "write"
        if opens or writer or ("IWrite" in declaring and declaring != _EVENT_LOG):
            self._found.writes.add(f"{declaring}.{name}")

    def _result(self, atom: _Atom) -> _Value:
        """What calling ``atom`` hands back."""
        if isinstance(atom, ast.arg):
            self._found.called.add(atom)
            return _NOTHING
        if isinstance(atom, _Closure):
            self._found.writes |= atom.body.writes
            self._found.acts |= atom.body.acts
            self._found.functions |= atom.body.functions
            self._found.called |= atom.body.called
            return atom.body.returned
        if isinstance(atom, _Recorder):
            self._found.acts.add(atom.name)
            return _NOTHING
        if isinstance(atom, _Class):
            for name in ("__init__", "__post_init__", "__new__"):
                self._reach(self._member(atom.cls, name))
            return frozenset({_Instance(atom.cls)})
        if isinstance(atom, _Instance):
            called = vars(atom.cls).get("__call__")
            if not isinstance(called, FunctionType):
                return frozenset({atom})
            atom = _Function(called)
        if not isinstance(atom, _Function):
            return _NOTHING
        if atom.plain is run_in_threadpool:
            return _NOTHING
        self._reach(frozenset({atom}))
        node = _definition(atom.plain)
        module = sys.modules.get(atom.plain.__module__)
        if node is None or module is None:
            return _NOTHING
        if (
            isinstance(node.returns, ast.Subscript)
            and isinstance(node.returns.value, ast.Name)
            and node.returns.value.id == "Callable"
        ):
            return _NOTHING if atom.plain in _READING else _direct(atom.plain).returned
        return _of_annotation(node.returns, module)

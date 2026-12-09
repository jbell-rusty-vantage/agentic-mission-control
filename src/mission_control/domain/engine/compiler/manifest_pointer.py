"""The manifest pointer and its one resolver (03, 7.3; ruling R-H).

RFC 6901's syntax, from the manifest's root, with one rule of its own: in a list whose entries
carry a `key` or a `name` (stages; workflow inputs, bindings, outputs and declared facts), an entry
is addressed by that key or name, never by its position. An entry with neither, or whose key is
not a string, is addressed by its position from 0. A finding inside one of two entries that share a
key points at the list.

    make_pointer(document, path)     the manifest pointer of a path of keys and positions
    find_path(document, pointer)     the path of keys and positions a manifest pointer addresses
    resolve_pointer(document, p)     the value a manifest pointer addresses
    apply_edit(document, edit)       the document with one edit applied (RFC 6902's meaning)

`missionctl`, Workflow authoring's edit by pointer (21) and every test call these. Pure.
"""

from __future__ import annotations

import copy
from collections.abc import Mapping, Sequence

from mission_control.domain.engine.compiler.findings import Edit
from mission_control.domain.engine.compiler.manifest_types import JsonPointer

PathPart = str | int


class PointerError(Exception):
    """A manifest pointer that addresses nothing in the document, or an edit that cannot apply."""


def escape(token: str) -> str:
    return token.replace("~", "~0").replace("/", "~1")


def unescape(token: str) -> str:
    return token.replace("~1", "/").replace("~0", "~")


def join(pointer: str, *tokens: str | int) -> JsonPointer:
    return JsonPointer(pointer + "".join("/" + escape(str(t)) for t in tokens))


def split(pointer: str) -> list[str]:
    if pointer == "":
        return []
    if not pointer.startswith("/"):
        raise PointerError(f"`{pointer}` is not a pointer: it does not start with `/`")
    return [unescape(token) for token in pointer[1:].split("/")]


def entry_name(entry: object) -> str | None:
    """The key or name an entry of a list is addressed by, or None: its position addresses it."""
    if not isinstance(entry, Mapping):
        return None
    for field in ("key", "name"):
        value = entry.get(field)
        if isinstance(value, str):
            return value
    return None


def make_pointer(
    document: object, path: Sequence[PathPart], by_position: Sequence[PathPart] | None = None
) -> JsonPointer:
    """The manifest pointer of `path`. The entry at `by_position` (a prefix of `path`) is
    addressed by its position whatever it carries, as for a mapping that repeats its own `key`."""
    out = ""
    node = document
    for depth, part in enumerate(path):
        if isinstance(part, int) and isinstance(node, Sequence) and not isinstance(node, str):
            entry = node[part] if 0 <= part < len(node) else None
            name = entry_name(entry)
            forced = by_position is not None and list(path[: depth + 1]) == list(by_position)
            if name is None or forced:
                out = join(out, part)
            elif sum(1 for other in node if entry_name(other) == name) > 1:
                return JsonPointer(out)  # one of two entries that share a key: the list
            else:
                out = join(out, name)
            node = entry
        else:
            out = join(out, part)
            node = node.get(part) if isinstance(node, Mapping) else None
    return JsonPointer(out)


def find_entry(node: Sequence[object], token: str) -> int | None:
    """The position of the entry of a list a token addresses: by its key or name; by a position
    of digits only an entry that carries neither, never a keyed entry (R-H)."""
    for index, entry in enumerate(node):
        if entry_name(entry) == token:
            return index
    if token.isdigit() and int(token) < len(node) and entry_name(node[int(token)]) is None:
        return int(token)
    return None


def walk_path(document: object, path: Sequence[PathPart]) -> object:
    """The node a path of keys and positions reaches, or None where it reaches nothing."""
    node = document
    for part in path:
        if isinstance(node, Mapping):
            node = node.get(part)
        elif isinstance(node, list) and isinstance(part, int) and 0 <= part < len(node):
            node = node[part]
        else:
            return None
    return node


def match_tokens(
    document: object, base: Sequence[PathPart], pattern: str
) -> list[tuple[tuple[PathPart, ...], object]]:
    """Every node a pointer pattern reaches from `base`, in the document's order: a manifest
    pointer relative to `base` in which `*` stands for every entry of a list (7.4)."""
    found: list[tuple[tuple[PathPart, ...], object]] = [(tuple(base), walk_path(document, base))]
    for token in split("/" + pattern.strip("/")) if pattern.strip("/") else []:
        reached: list[tuple[tuple[PathPart, ...], object]] = []
        for path, node in found:
            if token == "*" and isinstance(node, list):  # noqa: S105 (a pattern, not a secret)
                reached += [((*path, i), entry) for i, entry in enumerate(node)]
            elif isinstance(node, Mapping) and token in node:
                reached.append(((*path, token), node[token]))
            elif isinstance(node, list):
                index = find_entry(node, token)
                if index is not None:
                    reached.append(((*path, index), node[index]))
        found = reached
    return found


def find_path(document: object, pointer: str) -> tuple[PathPart, ...]:
    """The path of keys and positions the manifest pointer addresses. Raises PointerError where
    it addresses nothing."""
    path: list[PathPart] = []
    node: object = document
    for token in split(pointer):
        if isinstance(node, Mapping):
            if token not in node:
                raise PointerError(f"{pointer}: no key `{token}`")
            path.append(token)
            node = node[token]
        elif isinstance(node, Sequence) and not isinstance(node, str):
            index = find_entry(node, token)
            if index is None:
                raise PointerError(f"{pointer}: no entry `{token}`")
            path.append(index)
            node = node[index]
        else:
            raise PointerError(f"{pointer}: `{token}` is inside a value that holds nothing")
    return tuple(path)


def resolve_pointer(document: Mapping[str, object], pointer: JsonPointer) -> object:
    """The value the manifest pointer addresses. Raises PointerError where it addresses nothing."""
    return walk_path(document, find_path(document, pointer))


def apply_edit(document: Mapping[str, object], edit: Edit) -> Mapping[str, object]:
    """The document with the edit applied, by RFC 6902's meaning of `replace`, `add` and `remove`
    on a manifest pointer. The document given is not changed."""
    result = copy.deepcopy(dict(document))
    tokens = split(edit.pointer)
    if not tokens:
        if edit.op == "remove" or not isinstance(edit.value, Mapping):
            raise PointerError("the whole document can only be replaced by a mapping")
        return copy.deepcopy(dict(edit.value))
    parent = resolve_pointer(result, join("", *tokens[:-1]))
    last = tokens[-1]
    value = copy.deepcopy(edit.value)
    if isinstance(parent, dict):
        if edit.op != "add" and last not in parent:
            raise PointerError(f"{edit.pointer}: no key `{last}`")
        if edit.op == "remove":
            del parent[last]
        else:
            parent[last] = value
        return result
    if isinstance(parent, list):
        if edit.op == "add":
            if last == "-":
                parent.append(value)
                return result
            if not last.isdigit() or int(last) > len(parent):
                raise PointerError(f"{edit.pointer}: no position `{last}`")
            parent.insert(int(last), value)
            return result
        index = find_entry(parent, last)
        if index is None:
            raise PointerError(f"{edit.pointer}: no entry `{last}`")
        if edit.op == "remove":
            del parent[index]
        else:
            parent[index] = value
        return result
    raise PointerError(f"{edit.pointer}: its parent holds no keys")


def locate(
    value: object, positions: Mapping[tuple[str | int, ...], tuple[int, int]], pointer: str
) -> tuple[int, int, bool] | None:
    """The 1-based line and column a finding's pointer addresses in the manifest, and whether the
    node itself was found (`True`) or only its nearest written ancestor (`False`): a pointer may
    name a stage, binding or output by its key or name, and may address a field a profile set,
    which the manifest never wrote. None when not even the document's root has a position."""
    try:
        tokens = split(pointer)
    except PointerError:
        return None
    path: list[str | int] = []
    exact = True
    for token in tokens:
        if isinstance(value, Mapping) and token in value:
            path.append(token)
            value = value[token]
        elif isinstance(value, list):
            index = int(token) if token.isdigit() and int(token) < len(value) else None
            if index is None:
                index = next(
                    (
                        i
                        for i, row in enumerate(value)
                        if isinstance(row, Mapping) and token in (row.get("key"), row.get("name"))
                    ),
                    None,
                )
            if index is None:
                exact = False
                break
            path.append(index)
            value = value[index]
        else:
            exact = False
            break
    while path and tuple(path) not in positions:
        path.pop()
        exact = False
    at = positions.get(tuple(path))
    return None if at is None else (at[0] + 1, at[1] + 1, exact)

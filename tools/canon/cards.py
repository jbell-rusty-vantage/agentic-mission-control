"""The feature cards: the check of a card's front matter, `canon/cards.yaml`, and `feature_keys.py`.

    from cards import check_cards, make_cards_yaml, feature_keys, write_feature_keys

`check_cards` holds each card of `interviews/features/mc/` to 5.5 of specification 00 and gives the
lines of 5.5's form, `cards: <path>:<line>: <what is wrong>`, where `<line>` is the line of the
card's file. The pull runs it before it writes anything (A3, step 5b), then `make_cards_yaml` gives
`canon/cards.yaml` (5.8). `feature_keys` is A6: it reads `canon/cards.yaml` alone and gives
`src/mission_control/domain/surface/feature_keys.py`.

`tools/canon/` is a folder of modules, not a package. It imports nothing under `src/` or
`packages/`.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import yaml
from names import CanonUnreadable

CARDS_FOLDER = "interviews/features/mc"
CARDS_YAML = "canon/cards.yaml"
FEATURE_KEYS_PY = "src/mission_control/domain/surface/feature_keys.py"

CALLERS = ("person", "agent", "run", "service")
SURFACES = ("api", "mcp", "harness", "in_app_agent", "web")
CLUSTERS = ("mc", "knowledge", "content", "education", "evaluation")
STATUSES = ("draft", "in-interview", "final", "superseded")
RELEASES = ("?", "R1", "later", "out")
PROOF_STATES = ("not_read", "documented", "implemented", "tested", "integrated", "qualified")
CELL_PROOF_STATES = ("implemented", "tested", "integrated", "qualified")
ALIASES = ("journeys", "items", "mc_catalog", "subunits", "service_features")
CARD_KEYS = (
    "type",
    "key",
    "title",
    "cluster",
    "status",
    "release",
    "eval_target",
    "aliases",
    "decisions",
    "grid",
    "records",
    "codebases",
    "issues",
    "evals",
)
CELL_KEYS = ("actor", "surface", "value", "operation", "stories")

_KEY = re.compile(r"(?P<cluster>[a-z]+)\.[a-z][a-z0-9-]*")
_ISSUE = re.compile(r"(MCB|OVE)-[1-9][0-9]*")
_LATER = re.compile(r"later:.+")
_FAST = getattr(yaml, "CSafeLoader", yaml.SafeLoader)
# The front matter starts on the card's second line, and a mark counts lines from 0.
_FIRST_LINE = 2


class _Card:
    """One card's front matter, with the file's line of every key and cell."""

    def __init__(self, path: str, text: str) -> None:
        self.path = path
        self.lines: list[tuple[int, str]] = []
        self.data: dict[str, Any] | None = None
        self.node: yaml.MappingNode | None = None
        rows = text.splitlines()
        if not rows or rows[0].strip() != "---":
            self.say(1, "the card has no front matter: its first line is not ---")
            return
        end = next((i for i in range(1, len(rows)) if rows[i].strip() == "---"), None)
        if end is None:
            self.say(1, "the front matter has no closing line ---")
            return
        source = "\n".join(rows[1:end])
        try:
            node = yaml.compose(source, Loader=yaml.SafeLoader)
            data = yaml.load(source, Loader=yaml.SafeLoader)
        except yaml.YAMLError as error:
            mark = getattr(error, "problem_mark", None)
            line = _FIRST_LINE + mark.line if mark is not None else 1
            problem = getattr(error, "problem", None) or str(error).splitlines()[0]
            self.say(line, f"the front matter does not parse: {problem}")
            return
        if not isinstance(node, yaml.MappingNode) or not isinstance(data, dict):
            self.say(1, "the front matter is not a mapping")
            return
        self.node, self.data = node, data

    def say(self, line: int, what: str) -> None:
        self.lines.append((line, what))

    def text(self) -> list[str]:
        ordered = sorted(self.lines, key=_first)
        return [f"cards: {self.path}:{line}: {what}" for line, what in ordered]


def check_cards(cards: dict[str, str]) -> list[str]:
    """5.5's check of every card, path -> the card's whole text: the lines, card by card in the
    order given, each card's in the order of its lines. Pure; [] when every card holds."""
    read = [_Card(path, text) for path, text in cards.items()]
    for card in read:
        if card.data is not None and card.node is not None:
            _check_card(card, card.data, card.node)
    _check_unique_keys(read)
    return [line for card in read for line in card.text()]


def make_cards_yaml(cards: dict[str, str]) -> str:
    """The text of `canon/cards.yaml` (5.8), from cards that passed `check_cards`. Pure."""
    items = []
    for path, text in cards.items():
        front = front_matter(text)
        items.append({"key": front["key"], "path": path, "front_matter": front})
    items.sort(key=lambda item: str(item["key"]))
    body = yaml.dump(
        {"cards": items},
        Dumper=yaml.SafeDumper,
        sort_keys=False,
        allow_unicode=True,
        default_flow_style=False,
        width=4096,
    )
    head = (
        "# canon/cards.yaml: made by ./dev canon pull from the feature cards. Never edited by hand."
    )
    return head + "\n" + body


def front_matter(text: str) -> dict[str, Any]:
    """The YAML between a card's first two lines `---`, as YAML gives it."""
    rows = text.splitlines()
    end = next(i for i in range(1, len(rows)) if rows[i].strip() == "---")
    data = yaml.load("\n".join(rows[1:end]), Loader=yaml.SafeLoader)
    if not isinstance(data, dict):
        raise ValueError("the front matter is not a mapping")
    return data


def read_cards(workspace: Path) -> dict[str, str]:
    """Every card of the research workspace's `interviews/features/mc/`, path -> text, by path."""
    folder = workspace / CARDS_FOLDER
    return {
        f"{CARDS_FOLDER}/{file.name}": file.read_text(encoding="utf-8")
        for file in sorted(folder.glob("*.md"))
    }


def feature_keys(cards: dict[str, Any]) -> str:
    """A6: `feature_keys.py` from `canon/cards.yaml` as YAML gives it. Every card's key, sorted,
    whatever its status; the text `ruff format` leaves as it is. Pure."""
    keys = sorted(str(item["key"]) for item in cards.get("cards") or [])
    head = "# Generated by ./dev docs from canon/cards.yaml. Never edited by hand.\n"
    if not keys:
        return head + "FEATURE_KEYS: tuple[str, ...] = ()\n"
    body = "".join(f'    "{key}",\n' for key in keys)
    return head + "FEATURE_KEYS: tuple[str, ...] = (\n" + body + ")\n"


def write_feature_keys(root: Path) -> dict[str, str]:
    """A6 under `root`: reads `canon/cards.yaml` and nothing else. A file that is missing or does
    not parse raises `CanonUnreadable` (exit 2)."""
    try:
        text = (root / CARDS_YAML).read_text(encoding="utf-8")
    except FileNotFoundError as error:
        raise CanonUnreadable(f"cards: {CARDS_YAML}: missing") from error
    try:
        data = yaml.load(text, Loader=_FAST)  # noqa: S506 (a safe loader, libyaml's where present)
    except yaml.YAMLError as error:
        first = str(error).splitlines()[0] if str(error) else type(error).__name__
        raise CanonUnreadable(f"cards: {CARDS_YAML}: does not parse: {first}") from error
    if (
        not isinstance(data, dict)
        or not isinstance(data.get("cards"), list)
        or not all(isinstance(item, dict) and "key" in item for item in data["cards"])
    ):
        raise CanonUnreadable(f"cards: {CARDS_YAML}: does not parse: no list `cards` of keys")
    return {FEATURE_KEYS_PY: feature_keys(data)}


def _check_card(card: _Card, data: dict[str, Any], node: yaml.MappingNode) -> None:
    where = _places(node)

    def line(key: str) -> int:
        return _line(where[key][0]) if key in where else 1

    for key in CARD_KEYS:
        if key not in data:
            card.say(1, f"the front matter has no {key}")

    if "type" in data and data["type"] != "Feature Card":
        card.say(line("type"), f'type "{_shown(data["type"])}" is not Feature Card')
    cluster = data.get("cluster")
    if "cluster" in data and cluster != "mc":
        card.say(line("cluster"), f'cluster "{_shown(cluster)}" is not mc')
    if "key" in data:
        key = data["key"]
        match = _KEY.fullmatch(key) if isinstance(key, str) else None
        if (
            match is None
            or match["cluster"] not in CLUSTERS
            or (cluster in CLUSTERS and match["cluster"] != cluster)
        ):
            card.say(line("key"), f'key "{_shown(key)}" is not <cluster>.<slug>')
    if "title" in data and (not isinstance(data["title"], str) or not data["title"].strip()):
        card.say(line("title"), "title is not a plain name")
    if "status" in data and data["status"] not in STATUSES:
        card.say(
            line("status"),
            f'status "{_shown(data["status"])}" is not draft, in-interview, final or superseded',
        )
    if "release" in data and data["release"] not in RELEASES:
        card.say(
            line("release"),
            f'release "{_shown(data["release"])}" is not "?", "R1", "later" or "out"',
        )
    if "eval_target" in data and data["eval_target"] not in (*PROOF_STATES, "?"):
        card.say(
            line("eval_target"), f'eval_target "{_shown(data["eval_target"])}" is not a proof state'
        )
    aliases = data.get("aliases")
    if "aliases" in data and (
        not isinstance(aliases, dict)
        or set(aliases) != set(ALIASES)
        or not all(isinstance(value, list) for value in aliases.values())
    ):
        card.say(
            line("aliases"),
            "aliases holds the lists journeys, items, mc_catalog, subunits and service_features",
        )
    # `records` is held to its two keys only: the cards write items such as `mission-db: lane
    # features` unquoted, which YAML reads as mappings (00's build questions, entry 1).
    records = data.get("records")
    if "records" in data and (not isinstance(records, dict) or set(records) != {"reads", "writes"}):
        card.say(line("records"), "records holds the lists reads and writes")
    for key in ("decisions", "codebases", "issues", "evals"):
        if key in data and not _strings(data[key]):
            card.say(line(key), f"{key} is not a list of strings")
    if _strings(data.get("issues")):
        for issue in data["issues"]:
            if not _ISSUE.fullmatch(issue):
                card.say(line("issues"), f'issue "{issue}" is not MCB-<n> or OVE-<n>')

    if "grid" not in data:
        return
    grid, grid_node = data["grid"], where["grid"][1]
    if not isinstance(grid, list) or not isinstance(grid_node, yaml.SequenceNode):
        card.say(line("grid"), "the grid is not a list of cells")
        return
    wanted = len(CALLERS) * len(SURFACES)
    if len(grid) != wanted:
        card.say(
            line("grid"),
            f"the grid has {len(grid)} cells, and needs one for each of {len(CALLERS)} kinds of"
            f" caller on each of {len(SURFACES)} surfaces, {wanted}",
        )
    final = data.get("status") == "final"
    seen: set[tuple[str, str]] = set()
    for cell, cell_node in zip(grid, grid_node.value, strict=True):
        _check_cell(card, cell, cell_node, final, seen)
    unknown = sum(1 for cell in grid if isinstance(cell, dict) and cell.get("value") == "?")
    if final and unknown:
        are = "cell is" if unknown == 1 else "cells are"
        card.say(line("status"), f'status is final and {unknown} {are} "?"')


def _check_cell(
    card: _Card,
    cell: object,
    node: yaml.Node,
    final: bool,
    seen: set[tuple[str, str]],
) -> None:
    at = _line(node)
    if not isinstance(cell, dict) or not isinstance(node, yaml.MappingNode):
        card.say(at, "the cell is not a mapping")
        return
    where = _places(node)

    def line(key: str) -> int:
        return _line(where[key][0]) if key in where else at

    for key in CELL_KEYS:
        if key not in cell:
            card.say(at, f"the cell has no {key}")
    actor, surface, value = cell.get("actor"), cell.get("surface"), cell.get("value")
    if "actor" in cell and actor not in CALLERS:
        card.say(line("actor"), f'actor "{_shown(actor)}" is not one of {", ".join(CALLERS)}')
    if "surface" in cell and surface not in SURFACES:
        surfaces = ", ".join(SURFACES)
        card.say(line("surface"), f'surface "{_shown(surface)}" is not one of {surfaces}')
    if actor in CALLERS and surface in SURFACES:
        pair = (str(actor), str(surface))
        if pair in seen:
            card.say(at, f"the grid has a second cell for {actor} on {surface}")
        seen.add(pair)
    if "value" in cell and not (
        value in ("in", "?") or (isinstance(value, str) and re.fullmatch(r"N:.+", value))
    ):
        card.say(line("value"), f'value "{_shown(value)}" is not "in", "N:<reason>" or "?"')
    if "order" in cell:
        order = cell["order"]
        if value != "in":
            card.say(line("order"), 'order is a note of a cell whose value is "in"')
        elif not (order == "first" or (isinstance(order, str) and _LATER.fullmatch(order))):
            card.say(line("order"), f'order "{_shown(order)}" is not first or later:<condition>')
    if "today" in cell and cell["today"] not in CELL_PROOF_STATES:
        card.say(
            line("today"),
            f'today "{_shown(cell["today"])}" is not a proof state of a cell; a cell where nothing'
            " exists has no today",
        )
    operation = cell.get("operation")
    if "operation" in cell and not (operation is None or isinstance(operation, str)):
        card.say(line("operation"), "operation is not a canon name or null")
    stories = cell.get("stories")
    if "stories" in cell and not _strings(stories):
        card.say(line("stories"), "stories is not a list of strings")
    if final and value == "in" and not stories:
        card.say(at, 'the card is final and this cell is "in" with no story')


def _check_unique_keys(read: list[_Card]) -> None:
    """A key held by two cards: the line goes to every card but the first holder, the card whose
    file is named for the key, or else the first given."""
    holders: dict[str, list[_Card]] = {}
    for card in read:
        if card.data is not None and isinstance(card.data.get("key"), str):
            holders.setdefault(card.data["key"], []).append(card)
    for key, cards in holders.items():
        if len(cards) < 2:
            continue
        named = [card for card in cards if Path(card.path).name == f"{key}.md"]
        first = (named or cards)[0]
        for card in cards:
            if card is not first:
                assert card.node is not None
                at = _line(_places(card.node)["key"][0])
                card.say(at, f'key "{key}" is also the key of {first.path}')


def _places(node: yaml.MappingNode) -> dict[str, tuple[yaml.Node, yaml.Node]]:
    return {
        str(key.value): (key, value)
        for key, value in node.value
        if isinstance(key, yaml.ScalarNode)
    }


def _line(node: yaml.Node) -> int:
    return _FIRST_LINE + node.start_mark.line


def _first(item: tuple[int, str]) -> int:
    return item[0]


def _strings(value: object) -> bool:
    return isinstance(value, list) and all(isinstance(item, str) for item in value)


def _shown(value: object) -> str:
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "true" if value else "false"
    return str(value)

"""The Expression evaluator (03, 7.1 and A7; 02, 7.6): CEL for the seven places of ruling R-B.

`compile` refuses a text in the order of A7 and gives a `CelProgram` whose `checked` bytes are this
module's own: the RFC 8785 canonical JSON of the text, the facts it reads with their types, and the
CEL library's name and pinned version, never the library's own serialization. `eval` takes only a
`CelProgram`; it rebuilds the library's program from `checked` once in a process and follows CEL's
rules for a missing value, giving `None` for unknown. `functions` lists CEL's standard definitions
and macros, with no extension.

The library is `cel-expr-python`, pinned to one exact version and imported by this folder alone
(`imports.cel`). It parses and type-checks against declared identifier types; what it does not
give is here: the three bounds, counted on the parsed tree before macros are expanded (one node
for each expression node of CEL's own tree, so `scan.sdk_count > 0` is four nodes and three
deep); the names an expression reads and the functions it calls; the boolean result; the
character offset of an error, taken from the library's message.

Pure: no clock, no I/O but the library's installed version, read once; deterministic.
"""

from __future__ import annotations

import functools
import importlib.metadata
import json
import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Final, Literal, NewType, Protocol

from cel_expr_python import cel

FactName = NewType("FactName", str)  # `<stage key>.<fact>`, or a root of the place (O-03-5)
RefusalCode = NewType("RefusalCode", str)
FactType = Literal["boolean", "integer", "number", "string", "list_of_string"]

# The three bounds (R-03-34; 03, 15.3): starting values, first run by the watcher grammar.
MAX_EXPRESSION_CHARS: Final = 2048
MAX_EXPRESSION_NODES: Final = 64
MAX_EXPRESSION_DEPTH: Final = 12

CEL_LIBRARY: Final = "cel-expr-python"  # the distribution whose pinned version enters `checked`

EXPRESSION_INVALID: Final = RefusalCode("EXPRESSION_INVALID")
EXPRESSION_TOO_COSTLY: Final = RefusalCode("EXPRESSION_TOO_COSTLY")
FACT_UNKNOWN: Final = RefusalCode("FACT_UNKNOWN")


@dataclass(frozen=True)
class FactTypes:
    """The facts an expression may read at its place, with their types (A7)."""

    facts: Mapping[FactName, FactType]  # declared, system, given by a kind, roots of the place


@dataclass(frozen=True)
class CelProgram:
    """A compiled expression: what the compiled graph holds and `eval` takes (R-03-36)."""

    text: str
    checked: bytes  # this module's own bytes (A7); base64 in JSON
    reads: Sequence[FactName]  # the facts it reads, in name order
    nodes: int
    depth: int


@dataclass(frozen=True)
class ExpressionError:
    """Why `compile` refused a text: one of the three expression codes of 5.9."""

    code: RefusalCode  # EXPRESSION_INVALID, EXPRESSION_TOO_COSTLY or FACT_UNKNOWN
    reason: str | None
    message: str
    offset: int  # character offset in the text


@dataclass(frozen=True)
class ExpressionFunction:
    """One function or macro an expression may call."""

    name: str
    signature: str
    line: str  # one line of help, rendered on the registries' page


Facts = Mapping[FactName, bool | int | float | str | Sequence[str]]


class ExpressionEvaluator(Protocol):
    """03, 7.1: the one module for routes, `when`, `until` and the `where` of a wake rule."""

    def compile(self, text: str, fact_types: FactTypes) -> CelProgram | ExpressionError: ...

    def eval(self, program: CelProgram, facts: Facts) -> bool | None: ...  # None: unknown

    def functions(self) -> Sequence[ExpressionFunction]: ...


# --- The functions: CEL's standard definitions and macros, with no extension -------------------

_MACROS: Final = (
    ExpressionFunction("has", "has(e.f) -> bool", "Whether the field f of e is set."),
    ExpressionFunction(
        "all", "list.all(x, p) -> bool; map.all(k, p) -> bool", "Whether p holds for every element."
    ),
    ExpressionFunction(
        "exists",
        "list.exists(x, p) -> bool; map.exists(k, p) -> bool",
        "Whether p holds for at least one element.",
    ),
    ExpressionFunction(
        "exists_one",
        "list.exists_one(x, p) -> bool; map.exists_one(k, p) -> bool",
        "Whether p holds for exactly one element.",
    ),
    ExpressionFunction(
        "map",
        "list.map(x, e) -> list; list.map(x, p, e) -> list",
        "Each element transformed by e; with p, only the elements for which p holds.",
    ),
    ExpressionFunction("filter", "list.filter(x, p) -> list", "The elements for which p holds."),
)
_OPERATORS: Final = (
    ExpressionFunction("!_", "!bool -> bool", "Logical not."),
    ExpressionFunction("-_", "-int -> int; -double -> double", "Negation."),
    ExpressionFunction(
        "_&&_", "bool && bool -> bool", "Logical and: false wins over a missing value."
    ),
    ExpressionFunction(
        "_||_", "bool || bool -> bool", "Logical or: true wins over a missing value."
    ),
    ExpressionFunction("_?_:_", "bool ? A : A -> A", "The second value when true, else the third."),
    ExpressionFunction("_==_", "A == A -> bool", "Equality."),
    ExpressionFunction("_!=_", "A != A -> bool", "Inequality."),
    ExpressionFunction("_<_", "A < A -> bool", "Less than, on numbers, strings, bytes and times."),
    ExpressionFunction("_<=_", "A <= A -> bool", "Less than or equal."),
    ExpressionFunction("_>_", "A > A -> bool", "Greater than."),
    ExpressionFunction("_>=_", "A >= A -> bool", "Greater than or equal."),
    ExpressionFunction(
        "_+_", "int|uint|double|string|bytes|list + the same -> the same", "Sum or concatenation."
    ),
    ExpressionFunction("_-_", "int|uint|double - the same -> the same", "Difference."),
    ExpressionFunction("_*_", "int|uint|double * the same -> the same", "Product."),
    ExpressionFunction("_/_", "int|uint|double / the same -> the same", "Quotient."),
    ExpressionFunction("_%_", "int|uint % the same -> the same", "Remainder."),
    ExpressionFunction(
        "_[_]", "list(A)[int] -> A; map(K, V)[K] -> V", "An element by index or key."
    ),
    ExpressionFunction("@in", "A in list(A) -> bool; K in map(K, V) -> bool", "Membership."),
)
_STANDARD: Final = (
    ExpressionFunction("bool", "bool(bool|string) -> bool", "Conversion to bool."),
    ExpressionFunction("bytes", "bytes(bytes|string) -> bytes", "Conversion to bytes."),
    ExpressionFunction(
        "contains", "string.contains(string) -> bool", "Whether the string holds the other."
    ),
    ExpressionFunction(
        "double", "double(int|uint|double|string) -> double", "Conversion to double."
    ),
    ExpressionFunction("duration", "duration(string) -> duration", "A duration, such as '90s'."),
    ExpressionFunction("dyn", "dyn(A) -> dyn", "The value, its type checked at evaluation."),
    ExpressionFunction(
        "endsWith", "string.endsWith(string) -> bool", "Whether the string ends with the other."
    ),
    ExpressionFunction("getDate", "timestamp.getDate([zone]) -> int", "Day of the month, from 1."),
    ExpressionFunction(
        "getDayOfMonth", "timestamp.getDayOfMonth([zone]) -> int", "Day of the month, from 0."
    ),
    ExpressionFunction(
        "getDayOfWeek", "timestamp.getDayOfWeek([zone]) -> int", "Day of the week, Sunday 0."
    ),
    ExpressionFunction(
        "getDayOfYear", "timestamp.getDayOfYear([zone]) -> int", "Day of the year, from 0."
    ),
    ExpressionFunction("getFullYear", "timestamp.getFullYear([zone]) -> int", "The year."),
    ExpressionFunction(
        "getHours", "timestamp.getHours([zone]) -> int; duration.getHours() -> int", "Hours."
    ),
    ExpressionFunction(
        "getMilliseconds",
        "timestamp.getMilliseconds([zone]) -> int; duration.getMilliseconds() -> int",
        "Milliseconds.",
    ),
    ExpressionFunction(
        "getMinutes",
        "timestamp.getMinutes([zone]) -> int; duration.getMinutes() -> int",
        "Minutes.",
    ),
    ExpressionFunction("getMonth", "timestamp.getMonth([zone]) -> int", "Month, January 0."),
    ExpressionFunction(
        "getSeconds",
        "timestamp.getSeconds([zone]) -> int; duration.getSeconds() -> int",
        "Seconds.",
    ),
    ExpressionFunction("int", "int(int|uint|double|string|timestamp) -> int", "Conversion to int."),
    ExpressionFunction(
        "matches",
        "matches(string, string) -> bool; string.matches(string) -> bool",
        "Whether the string matches the RE2 pattern.",
    ),
    ExpressionFunction(
        "size",
        "size(string|bytes|list|map) -> int; string|bytes|list|map.size() -> int",
        "The length.",
    ),
    ExpressionFunction(
        "startsWith",
        "string.startsWith(string) -> bool",
        "Whether the string starts with the other.",
    ),
    ExpressionFunction("string", "string(A) -> string", "Conversion to string."),
    ExpressionFunction(
        "timestamp", "timestamp(string) -> timestamp", "A time, from RFC 3339 text."
    ),
    ExpressionFunction("type", "type(A) -> type", "The type of the value."),
    ExpressionFunction("uint", "uint(int|uint|double|string) -> uint", "Conversion to uint."),
)
_FUNCTIONS: Final = _MACROS + _OPERATORS + _STANDARD
_FUNCTION_NAMES: Final = frozenset(function.name for function in _FUNCTIONS)
_COMPREHENSIONS: Final = frozenset({"all", "exists", "exists_one", "map", "filter"})


# --- The parsed tree, before macros are expanded -----------------------------------------------


@dataclass(frozen=True)
class _Node:
    """One expression node of CEL's own tree: `ident`, `select`, `call`, `member_call` (its first
    child the target), `const`, `list`, `map` or `struct`."""

    kind: str
    name: str
    offset: int
    children: tuple[_Node, ...] = ()


@dataclass(frozen=True)
class _Token:
    kind: str  # word, int, uint, double, string, punct, end
    text: str
    offset: int


class _ParseError(Exception):
    def __init__(self, message: str, offset: int) -> None:
        super().__init__(message)
        self.message = message
        self.offset = offset


class _TooDeep(Exception):
    """The text nests further than this parser follows; the library refuses it first."""


_MAX_NESTING: Final = 64  # brackets this parser follows; the library's own parser stops at 32
_SPACE: Final = frozenset(" \t\n\r\f")
_STRING_START: Final = re.compile(r"(?:[rR][bB]?|[bB][rR]?)?(?=[\"'])")
_NUMBER: Final = re.compile(
    r"(?P<uint>0[xX][0-9a-fA-F]+[uU])|(?P<hex>0[xX][0-9a-fA-F]+)"
    r"|(?P<double>[0-9]*\.[0-9]+(?:[eE][+-]?[0-9]+)?|[0-9]+[eE][+-]?[0-9]+)"
    r"|(?P<decimal_uint>[0-9]+[uU])|(?P<int>[0-9]+)"
)
_WORD: Final = re.compile(r"[_a-zA-Z][_a-zA-Z0-9]*")
_PUNCT: Final = ("==", "!=", "<=", ">=", "&&", "||", *"<>!+-*/%?:.,()[]{}")
_NUMBER_KINDS: Final = {
    "uint": "uint",
    "hex": "int",
    "double": "double",
    "decimal_uint": "uint",
    "int": "int",
}


def _string_end(text: str, start: int, prefix: str) -> int:
    raw = "r" in prefix.lower()
    position = start + len(prefix)
    quote = text[position : position + 3]
    if quote not in ('"""', "'''"):
        quote = text[position]
    position += len(quote)
    while position < len(text):
        if text.startswith(quote, position):
            return position + len(quote)
        char = text[position]
        if char == "\\" and not raw:
            position += 2
            continue
        if len(quote) == 1 and char in "\r\n":
            break
        position += 1
    raise _ParseError("a string is not closed", start)


def _tokens(text: str) -> list[_Token]:
    tokens: list[_Token] = []
    position = 0
    while position < len(text):
        char = text[position]
        if char in _SPACE:
            position += 1
            continue
        if text.startswith("//", position):
            end = text.find("\n", position)
            position = len(text) if end < 0 else end
            continue
        string = _STRING_START.match(text, position)
        if string is not None:
            end = _string_end(text, position, string.group())
            tokens.append(_Token("string", text[position:end], position))
            position = end
            continue
        number = _NUMBER.match(text, position)
        if number is not None and (char != "." or number.lastgroup == "double"):
            kind = _NUMBER_KINDS[number.lastgroup or "int"]
            tokens.append(_Token(kind, number.group(), position))
            position = number.end()
            continue
        word = _WORD.match(text, position)
        if word is not None:
            tokens.append(_Token("word", word.group(), position))
            position = word.end()
            continue
        punct = next((p for p in _PUNCT if text.startswith(p, position)), None)
        if punct is None:
            raise _ParseError(f"unexpected character {char!r}", position)
        tokens.append(_Token("punct", punct, position))
        position += len(punct)
    tokens.append(_Token("end", "", len(text)))
    return tokens


_RELATIONS: Final = {
    "<": "_<_",
    "<=": "_<=_",
    ">": "_>_",
    ">=": "_>=_",
    "==": "_==_",
    "!=": "_!=_",
}
_ADDITIVE: Final = {"+": "_+_", "-": "_-_"}
_MULTIPLICATIVE: Final = {"*": "_*_", "/": "_/_", "%": "_%_"}
_LITERAL_WORDS: Final = frozenset({"true", "false", "null"})


def _balance(function: str, terms: list[_Node], operators: list[int], low: int, high: int) -> _Node:
    """CEL's balanced tree of a chain of `&&` or `||` (the parser's ExpressionBalancer)."""
    middle = (low + high + 1) // 2
    left = terms[middle] if middle == low else _balance(function, terms, operators, low, middle - 1)
    right = (
        terms[middle + 1]
        if middle == high
        else _balance(function, terms, operators, middle + 1, high)
    )
    return _Node("call", function, operators[middle], (left, right))


class _Parser:
    """CEL's grammar (cel-spec, langdef), building the tree before macros are expanded."""

    def __init__(self, text: str) -> None:
        self.tokens = _tokens(text)
        self.index = 0
        self.nesting = 0

    def peek(self, ahead: int = 0) -> _Token:
        return self.tokens[min(self.index + ahead, len(self.tokens) - 1)]

    def take(self) -> _Token:
        token = self.peek()
        self.index += 1
        return token

    def at(self, punct: str, ahead: int = 0) -> bool:
        token = self.peek(ahead)
        return token.kind == "punct" and token.text == punct

    def expect(self, punct: str) -> _Token:
        token = self.take()
        if token.kind != "punct" or token.text != punct:
            raise _ParseError(
                f"expected {punct!r}, found {token.text or 'the end'!r}", token.offset
            )
        return token

    def enter(self) -> None:
        self.nesting += 1
        if self.nesting > _MAX_NESTING:
            raise _TooDeep

    def leave(self) -> None:
        self.nesting -= 1

    def parse(self) -> _Node:
        node = self.expression()
        token = self.peek()
        if token.kind != "end":
            raise _ParseError(f"unexpected {token.text!r}", token.offset)
        return node

    def expression(self) -> _Node:
        condition = self.logical("||")
        if not self.at("?"):
            return condition
        question = self.take()
        self.enter()
        chosen = self.logical("||")
        self.expect(":")
        other = self.expression()
        self.leave()
        return _Node("call", "_?_:_", question.offset, (condition, chosen, other))

    def logical(self, operator: str) -> _Node:
        def lower() -> _Node:
            return self.logical("&&") if operator == "||" else self.relation()

        terms = [lower()]
        operators: list[int] = []
        while self.at(operator):
            operators.append(self.take().offset)
            terms.append(lower())
        if not operators:
            return terms[0]
        return _balance(f"_{operator}_", terms, operators, 0, len(operators) - 1)

    def relation(self) -> _Node:
        node = self.binary(_ADDITIVE, self.multiplicative)
        while True:
            token = self.peek()
            if token.kind == "punct" and token.text in _RELATIONS:
                function = _RELATIONS[token.text]
            elif token.kind == "word" and token.text == "in":
                function = "@in"
            else:
                return node
            self.take()
            right = self.binary(_ADDITIVE, self.multiplicative)
            node = _Node("call", function, token.offset, (node, right))

    def multiplicative(self) -> _Node:
        return self.binary(_MULTIPLICATIVE, self.unary)

    def binary(self, functions: Mapping[str, str], lower: Callable[[], _Node]) -> _Node:
        node = lower()
        while self.peek().kind == "punct" and self.peek().text in functions:
            token = self.take()
            node = _Node("call", functions[token.text], token.offset, (node, lower()))
        return node

    def unary(self) -> _Node:
        token = self.peek()
        if token.kind != "punct" or token.text not in ("!", "-"):
            return self.member()
        count = 0
        while self.at(token.text):
            self.take()
            count += 1
        if token.text == "-" and count == 1 and self.peek().kind in ("int", "double"):
            literal = self.take()
            return self.suffixes(_Node("const", f"-{literal.text}", token.offset))
        operand = self.member()
        if count % 2 == 0:
            return operand
        return _Node("call", f"{token.text}_", token.offset, (operand,))

    def member(self) -> _Node:
        return self.suffixes(self.primary())

    def suffixes(self, node: _Node) -> _Node:
        while True:
            if self.at("."):
                dot = self.take()
                name = self.take()
                if name.kind != "word":
                    raise _ParseError("expected a field or function name", name.offset)
                if self.at("("):
                    node = _Node("member_call", name.text, name.offset, (node, *self.arguments()))
                else:
                    node = _Node("select", name.text, dot.offset, (node,))
            elif self.at("["):
                opening = self.take()
                self.enter()
                index = self.expression()
                self.expect("]")
                self.leave()
                node = _Node("call", "_[_]", opening.offset, (node, index))
            else:
                return node

    def arguments(self) -> tuple[_Node, ...]:
        self.expect("(")
        self.enter()
        found: list[_Node] = []
        if not self.at(")"):
            found.append(self.expression())
            while self.at(","):
                self.take()
                found.append(self.expression())
        self.expect(")")
        self.leave()
        return tuple(found)

    def struct_ahead(self) -> bool:
        ahead = 0
        while self.at(".", ahead) and self.peek(ahead + 1).kind == "word":
            ahead += 2
        return self.at("{", ahead)

    def primary(self) -> _Node:
        token = self.take()
        if token.kind == "punct" and token.text == ".":
            name = self.take()
            if name.kind != "word":
                raise _ParseError("expected a name after '.'", name.offset)
            return self.named(name, token.offset)
        if token.kind == "word":
            if token.text in _LITERAL_WORDS:
                return _Node("const", token.text, token.offset)
            if token.text == "in":
                raise _ParseError("'in' is not a value", token.offset)
            return self.named(token, token.offset)
        if token.kind in ("int", "uint", "double", "string"):
            return _Node("const", token.text, token.offset)
        if token.kind == "punct" and token.text == "(":
            self.enter()
            inner = self.expression()
            self.expect(")")
            self.leave()
            return inner
        if token.kind == "punct" and token.text == "[":
            return _Node("list", "", token.offset, self.items("]", entries=False))
        if token.kind == "punct" and token.text == "{":
            return _Node("map", "", token.offset, self.items("}", entries=True))
        raise _ParseError(
            f"expected an expression, found {token.text or 'the end'!r}", token.offset
        )

    def named(self, name: _Token, offset: int) -> _Node:
        if self.at("("):
            return _Node("call", name.text, name.offset, self.arguments())
        if not self.struct_ahead():
            return _Node("ident", name.text, offset)
        qualified = [name.text]
        while self.at("."):
            self.take()
            qualified.append(self.take().text)
        self.take()  # the `{` struct_ahead found
        self.enter()
        values: list[_Node] = []
        while not self.at("}"):
            field = self.take()
            if field.kind != "word":
                raise _ParseError("expected a field name", field.offset)
            self.expect(":")
            values.append(self.expression())
            if not self.at(","):
                break
            self.take()
        self.expect("}")
        self.leave()
        return _Node("struct", ".".join(qualified), offset, tuple(values))

    def items(self, closing: str, *, entries: bool) -> tuple[_Node, ...]:
        self.enter()
        found: list[_Node] = []
        while not self.at(closing):
            found.append(self.expression())
            if entries:
                self.expect(":")
                found.append(self.expression())
            if not self.at(","):
                break
            self.take()
        self.expect(closing)
        self.leave()
        return tuple(found)


# --- What the tree measures and reads -----------------------------------------------------------


@dataclass(frozen=True)
class _Measure:
    nodes: int
    depth: int
    nodes_offset: int  # where the node past the bound starts, in source order
    depth_offset: int  # where the first node past the depth bound starts


def _measure(root: _Node) -> _Measure:
    offsets: list[int] = []
    deep_offsets: list[int] = []
    depth = 0
    stack = [(root, 1)]
    while stack:
        node, level = stack.pop()
        offsets.append(node.offset)
        depth = max(depth, level)
        if level > MAX_EXPRESSION_DEPTH:
            deep_offsets.append(node.offset)
        stack.extend((child, level + 1) for child in node.children)
    offsets.sort()
    return _Measure(
        nodes=len(offsets),
        depth=depth,
        nodes_offset=offsets[min(MAX_EXPRESSION_NODES, len(offsets) - 1)],
        depth_offset=min(deep_offsets, default=0),
    )


def _dotted(node: _Node) -> tuple[str, int] | None:
    """The dotted name a select chain over an identifier reads, and where it starts."""
    fields: list[str] = []
    while node.kind == "select":
        fields.append(node.name)
        node = node.children[0]
    if node.kind != "ident":
        return None
    return ".".join([node.name, *reversed(fields)]), node.offset


def _reads(root: _Node) -> list[tuple[str, int]]:
    """Every longest dotted name the expression reads, in source order; a name a comprehension
    macro binds is skipped (A7 step 5)."""
    found: list[tuple[str, int]] = []
    stack: list[tuple[_Node, frozenset[str]]] = [(root, frozenset())]
    while stack:
        node, bound = stack.pop()
        dotted = _dotted(node)
        if dotted is not None:
            if dotted[0].split(".", 1)[0] not in bound:
                found.append(dotted)
            continue
        arguments = node.children[1:]
        if (
            node.kind == "member_call"
            and node.name in _COMPREHENSIONS
            and len(arguments) in ((2, 3) if node.name == "map" else (2,))
            and arguments[0].kind == "ident"
        ):
            inner = bound | {arguments[0].name}
            stack.append((node.children[0], bound))
            stack.extend((argument, inner) for argument in arguments[1:])
            continue
        stack.extend((child, bound) for child in node.children)
    return sorted(found, key=lambda read: read[1])


def _calls(root: _Node) -> list[tuple[str, int]]:
    """Every function the expression calls, macros and operators included, in source order."""
    found: list[tuple[str, int]] = []
    stack = [root]
    while stack:
        node = stack.pop()
        if node.kind in ("call", "member_call"):
            found.append((node.name, node.offset))
        stack.extend(node.children)
    return sorted(found, key=lambda call: call[1])


# --- The library ------------------------------------------------------------------------------

_LIBRARY_ERROR: Final = re.compile(r"ERROR: <input>:(\d+):(\d+): ([^\n]*)")
_RECURSION: Final = "recursion limit exceeded"


def _library_error(text: str, error: Exception) -> tuple[str, int]:
    """The first message of the library's error and its character offset in the text."""
    message = str(error)
    found = _LIBRARY_ERROR.search(message)
    if found is None:
        return message.splitlines()[0] if message else type(error).__name__, 0
    line, column = int(found.group(1)), int(found.group(2))
    start = sum(len(before) + 1 for before in text.split("\n")[: line - 1])
    return found.group(3).strip(), min(start + column - 1, len(text))


@functools.cache
def _library_version() -> str:
    return importlib.metadata.version(CEL_LIBRARY)


@functools.cache
def _parser_env() -> Any:
    return cel.NewEnv()


def _cel_type(fact_type: str) -> Any:
    types: dict[str, Any] = {
        "boolean": cel.Type.BOOL,
        "integer": cel.Type.INT,
        "number": cel.Type.DOUBLE,
        "string": cel.Type.STRING,
        "list_of_string": cel.Type.List(cel.Type.STRING),
    }
    return types[fact_type]


def _checking_env(facts: Sequence[tuple[str, str]]) -> Any:
    return cel.NewEnv(variables={name: _cel_type(fact_type) for name, fact_type in facts})


def _compiled_bytes(text: str, facts: Sequence[tuple[str, str]]) -> bytes:
    """A7: RFC 8785 canonical JSON, in UTF-8, of the text, the facts read and the library. Every
    value is a string or a list of strings, for which sorted keys, no spaces and JSON's minimal
    escapes are the canonical form."""
    document = {
        "facts": [[name, fact_type] for name, fact_type in facts],
        "library": {"name": CEL_LIBRARY, "version": _library_version()},
        "text": text,
    }
    return json.dumps(document, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()


@functools.cache
def _rebuild(checked: bytes) -> tuple[Any, tuple[tuple[str, str], ...]]:
    """The library's program from a `CelProgram`'s bytes, once for each program in a process."""
    document = json.loads(checked)
    facts = tuple((str(name), str(fact_type)) for name, fact_type in document["facts"])
    return _checking_env(facts).compile(document["text"]), facts


_ABSENT: Final = object()


def _cel_value(fact_type: str, value: object) -> object:
    """A fact's value as the library takes it, or _ABSENT when it is not of the fact's type."""
    if fact_type == "boolean":
        return value if isinstance(value, bool) else _ABSENT
    if isinstance(value, bool):
        return _ABSENT
    if fact_type == "integer":
        return value if isinstance(value, int) else _ABSENT
    if fact_type == "number":
        return float(value) if isinstance(value, int | float) else _ABSENT
    if fact_type == "string":
        return value if isinstance(value, str) else _ABSENT
    if isinstance(value, list | tuple) and all(isinstance(item, str) for item in value):
        return list(value)
    return _ABSENT


def _error(code: RefusalCode, reason: str | None, message: str, offset: int) -> ExpressionError:
    return ExpressionError(code=code, reason=reason, message=message, offset=offset)


class CelExpressionEvaluator:
    """The Expression evaluator over `cel-expr-python`."""

    def functions(self) -> Sequence[ExpressionFunction]:
        return _FUNCTIONS

    def compile(self, text: str, fact_types: FactTypes) -> CelProgram | ExpressionError:
        if len(text) > MAX_EXPRESSION_CHARS:  # 1.
            return _error(
                EXPRESSION_TOO_COSTLY,
                "length",
                f"the expression is {len(text)} characters; the bound is {MAX_EXPRESSION_CHARS}",
                MAX_EXPRESSION_CHARS,
            )
        tree, refusal, deep = self._parse(text)  # 2.
        if refusal is not None:
            return refusal
        measure = _measure(tree)
        if measure.nodes > MAX_EXPRESSION_NODES:  # 3.
            return _error(
                EXPRESSION_TOO_COSTLY,
                "nodes",
                f"the expression has {measure.nodes} nodes; the bound is {MAX_EXPRESSION_NODES}",
                measure.nodes_offset,
            )
        if measure.depth > MAX_EXPRESSION_DEPTH or deep:  # 4.
            return self._too_deep(measure.depth, measure.depth_offset)
        reads = _reads(tree)
        for name, offset in reads:  # 5.
            if FactName(name) not in fact_types.facts:
                return _error(FACT_UNKNOWN, None, f"`{name}` is not a fact of this place", offset)
        for name, offset in _calls(tree):  # 6.
            if name not in _FUNCTION_NAMES:
                return _error(
                    EXPRESSION_INVALID,
                    "function",
                    f"`{name}` is not a function the Expression evaluator lists",
                    offset,
                )
        facts = sorted({(name, fact_types.facts[FactName(name)]) for name, _ in reads})
        try:  # 7.
            program = _checking_env(facts).compile(text)
        except RuntimeError as error:
            message, offset = _library_error(text, error)
            return _error(EXPRESSION_INVALID, "type", message, offset)
        result = program.return_type()
        if result != cel.Type.BOOL:  # 8.
            return _error(
                EXPRESSION_INVALID,
                "not_boolean",
                f"the result is {str(result.name()).lower()}, not bool",
                0,
            )
        return CelProgram(  # 9.
            text=text,
            checked=_compiled_bytes(text, facts),
            reads=tuple(FactName(name) for name, _ in facts),
            nodes=measure.nodes,
            depth=measure.depth,
        )

    def eval(self, program: CelProgram, facts: Facts) -> bool | None:
        library_program, declared = _rebuild(program.checked)
        data: dict[str, object] = {}
        for name, fact_type in declared:
            value = _cel_value(fact_type, facts.get(FactName(name), _ABSENT))
            if value is not _ABSENT:
                data[name] = value
        try:
            result = library_program.eval(data=data)
        except (RuntimeError, OverflowError, TypeError, ValueError):
            return None  # a value the library cannot hold is a missing one
        if result.type() != cel.Type.BOOL:
            return None  # an error or a missing value CEL's rules did not decide: unknown
        return bool(result.value())

    @staticmethod
    def _parse(text: str) -> tuple[_Node, ExpressionError | None, bool]:
        """A7 step 2: the library's parse decides a syntax error and its offset; this module's own
        parse gives the tree that steps 3 to 6 read. A text nested deeper than the library's
        parser reads is too deep, decided after the nodes are counted."""
        empty = _Node("const", "", 0)
        surrogate = next((i for i, char in enumerate(text) if "\ud800" <= char <= "\udfff"), None)
        if surrogate is not None:
            return empty, _error(EXPRESSION_INVALID, "parse", "not valid Unicode", surrogate), False
        deep = False
        try:
            _parser_env().compile(text, disable_check=True)
        except RuntimeError as error:
            if _RECURSION not in str(error):
                message, offset = _library_error(text, error)
                return empty, _error(EXPRESSION_INVALID, "parse", message, offset), False
            deep = True
        try:
            return _Parser(text).parse(), None, deep
        except (_TooDeep, RecursionError):
            return empty, CelExpressionEvaluator._too_deep(None, 0), True
        except _ParseError as error:
            if deep:
                return empty, CelExpressionEvaluator._too_deep(None, error.offset), True
            return empty, _error(EXPRESSION_INVALID, "parse", error.message, error.offset), False

    @staticmethod
    def _too_deep(depth: int | None, offset: int) -> ExpressionError:
        if depth is None or depth <= MAX_EXPRESSION_DEPTH:
            message = (
                "the expression nests deeper than CEL's parser reads; "
                f"the bound is {MAX_EXPRESSION_DEPTH}"
            )
        else:
            message = f"the expression is {depth} deep; the bound is {MAX_EXPRESSION_DEPTH}"
        return _error(EXPRESSION_TOO_COSTLY, "depth", message, offset)


__all__ = [
    "CEL_LIBRARY",
    "EXPRESSION_INVALID",
    "EXPRESSION_TOO_COSTLY",
    "FACT_UNKNOWN",
    "MAX_EXPRESSION_CHARS",
    "MAX_EXPRESSION_DEPTH",
    "MAX_EXPRESSION_NODES",
    "CelExpressionEvaluator",
    "CelProgram",
    "ExpressionError",
    "ExpressionEvaluator",
    "ExpressionFunction",
    "FactName",
    "FactType",
    "FactTypes",
    "Facts",
    "RefusalCode",
]

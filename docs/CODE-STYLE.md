# Code style: how refactored code reads

Apply this style to new and rewritten code. Keep purely mechanical edits focused on the move
or import change. Approved by John on 2026-12-10 with the operation-domains refactor. The bar: a reader
who knows Python but not Mission Control's specifications can follow the code.

## Names
- A function is a verb that says what it returns: `read_published_view`, not `_row`.
- A class is a noun for what it is: `ItemStore`, `WorkflowPublisher`; not an activity
  (`Navigation`) or a phrase that reads like a verb (`DraftCheck`).
- No one- or two-letter names outside comprehensions and loop indices: not `t`, `c`, `e`, `r`,
  `s`, `p`, `out`, `doc`, `loc`, `nxt`.
- A leading `_` means "not called outside this module", and nothing else. A helper another
  module imports gets a public name.
- No method named like a built-in that annotations use (`list`, `dict`, `set`, `type`): on this
  repository's Python 3.13 a later `list[...]` annotation in the same class fails at import.
- A constant, not a magic number, each with a comment saying why that value.
- One word for one thing:

| Thing | Use | Not |
| --- | --- | --- |
| catalog snapshot id | `stamp` | `identity` |
| catalog version counter | `generation` | |
| `kind:item@version` | `ref` | |
| whose view of the catalog a call reads | `catalog_viewer` (property), `viewer` (parameter) | `catalog_principal`, `owner`, `principal` |
| the tenant's owner principal | `tenant_owner` | `owner` |
| the one making this call (`call.actor_chain[-1]`) | `caller` | |
| an expected failure, as data | `Refusal` | |
| a refusal carried by an exception | `Refused` | |

## Shape
- About 40 lines per function. Over 60 needs a reason in its docstring.
- A long function becomes a short one that reads as named steps.
- A handler makes one service call. A service holds the use case. The domain holds pure rules.
- `./dev check imports` holds the layers of an operation: a spec imports types only
  (`imports.surface`); a handler imports its services and domain types, no port, adapter or
  driver (`imports.handler`), and no other domain's handlers (`imports.handler_independence`);
  the engine and the scheduler and work processes never import a handler, a spec or the
  dispatcher (`imports.engine_door`). A type both a spec and the engine need lives in `domain/`.
- Do not reach through another object's collaborators (`gate.rows`): inject what you need.
- Build wide dataclasses with keywords.
- A closure that holds a use case becomes a class.
- Protocols (ports) live in `application/ports/`, named `<module>_port.py` holding `<Module>Port`.

## Docstrings
- Every touched module, class and public function has one. The first line says what it does, in
  plain English.
- A module's docstring says what is in the file, who calls it, and what it calls.
- A public function with arguments uses Google style: `Args:`, `Returns:`, `Raises:`.
- Specification ids go on a last `Spec:` line, as a pointer, never as the explanation.
- A class docstring may end with `Used by:`, `Calls:` and `Spec:` lines.
- Comments say why, not what. Keep the good ones.
- The check: `python -c "import <module> as m; help(m)"` prints a page a reader can follow.

## Errors
- A refusal is an expected failure, as data. Catalog and workflow services raise their domain's
  typed exceptions or `Refused`; each domain maps them once, and the dispatcher applies the map.
  No `try/except` in a handler.
- No service or handler returns an edge code (`REQUEST_INVALID`, `PERSON_ONLY`, ...).
- A limit on a request value is a constraint on the spec, never a check in a service; a rule
  across fields or against stored state is a domain rule with a registered code.

## Types
- Every function has parameter and return types. `Any` only at a JSON boundary, with a comment.
- Typed values, not stringly typed ones.

## Documentation is tended by hand
- The existing checks still run. The refactor adds no documentation hooks (John, 2026-12-10). Each change updates, by
  hand, the documents that name what it changed: `.sdlc/modules.json`, `features/*.md`,
  `directives.toml` paths, `tools/quality/*.toml` paths, `skills/**`, `docs/*.md`; then
  `./dev docs`.
- Line counts may rise: docstrings add lines. The measure is the size of each function and what
  `help()` shows.

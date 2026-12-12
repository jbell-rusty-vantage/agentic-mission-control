"""03's entries of the registry of codes (5.9): thirty-four refusal codes, three open item codes and
three warning codes, each with its owner, its reasons, its meaning and what to change (R-03-42).

Every refusal of 03 is `fixable` and not safe to retry, but `WORLD_UNAVAILABLE`, which is `passing`
and safe to retry. An open item's code and a warning's code carry no kind and no `retry_safe`.
"""

from __future__ import annotations

from mission_control.domain.engine.compiler.compile_types import UNSTABLE, CodeEntry

OWNER = "03-manifest-and-compiler"  # the owning specification's key (7.4)


def _refusal(code: str, reasons: tuple[str, ...], meaning: str, change: str) -> CodeEntry:
    passing = code == "WORLD_UNAVAILABLE"
    return CodeEntry(
        code=code,
        list="refusal",
        owner=OWNER,
        reasons=reasons,
        kind="passing" if passing else "fixable",
        retry_safe=passing,
        meaning=meaning,
        what_to_change=change,
    )


def _open(code: str, meaning: str, change: str) -> CodeEntry:
    return CodeEntry(code, "open_item", OWNER, (), None, None, meaning, change)


def _warning(code: str, reasons: tuple[str, ...], meaning: str, change: str) -> CodeEntry:
    return CodeEntry(code, "warning", OWNER, reasons, None, None, meaning, change)


SETTING_REASONS = (
    "max_sessions",
    "gated_tool_classes",
    "capabilities",
    "approval_policy",
    "grants",
)
PROOF_STATES = ("documented", "implemented", "tested", "integrated")

CODES_OF_03: tuple[CodeEntry, ...] = (
    _refusal(
        "SCHEMA_INVALID",
        (
            "too_large",
            "not_yaml",
            "duplicate_key",
            "unknown_key",
            "missing_key",
            "wrong_type",
            "bad_value",
            "reserved_name",
        ),
        "The manifest is not one YAML 1.2 document the manifest schema accepts.",
        "Change the key or the value named, as the manifest schema says.",
    ),
    _refusal(
        "KIND_UNKNOWN",
        (),
        "A stage has a kind that is not one of the registered kinds.",
        "Write one of the eleven kinds.",
    ),
    _refusal(
        "KIND_NO_RUNTIME",
        (),
        "A stage has a registered kind that this release of Mission Control cannot run.",
        "Use a kind this release runs.",
    ),
    _refusal(
        "KEY_DUPLICATE",
        ("stage", "input", "binding", "output", "fact", "item"),
        "Two entries of one list share a key or a name.",
        "Rename one of them.",
    ),
    _refusal(
        "REF_UNRESOLVED",
        ("no_such_stage", "no_such_input", "fragment_reference"),
        "A reference inside the manifest names nothing in its scope.",
        "Name a stage, an input or an output that exists there.",
    ),
    _refusal(
        "BINDING_SOURCE_UNKNOWN",
        (),
        "A binding's source is not a form of the closed list of binding sources.",
        "Write a binding source of the closed list.",
    ),
    _refusal(
        "BINDING_OUT_OF_SCOPE",
        (),
        "A binding names a stage that exists, which the scope rule does not let it bind.",
        "Bind the container's export, or declare an input of the subgraph and bind it from "
        "outside.",
    ),
    _refusal(
        "BINDING_SELECTOR_NOT_ALLOWED",
        ("wrong_place", "never_authored"),
        "A binding uses a selector where it is not allowed, or one that is never authored.",
        "Use the selector only where the binding sources table allows it.",
    ),
    _refusal(
        "BINDING_UNCOVERED",
        ("no_such_output", "field", "form", "fact", "size", "select"),
        "A producer's promise does not cover what a consumer's binding needs.",
        "Change the producer's output contract or the consumer's need.",
    ),
    _refusal(
        "GRAPH_CYCLE",
        (),
        "Bindings, orderings and routes form a cycle among stages.",
        "Remove one edge of the cycle, or put the stages in a `loop`.",
    ),
    _refusal(
        "CALL_CYCLE",
        (),
        "A `call` stage reaches the workflow being compiled.",
        "Call another workflow, or write the work as stages.",
    ),
    _refusal(
        "ROUTE_INVALID",
        ("other_container", "own_stage"),
        "A route releases a stage outside its own container, or its own stage.",
        "Release a stage of the same container.",
    ),
    _refusal(
        "NAME_NOT_FOUND",
        (),
        "A ref names nothing in this tenant's catalog.",
        "Find the item and write its ref.",
    ),
    _refusal(
        "NAME_NOT_ADMITTED",
        ("candidate", "not_runnable"),
        "A ref names an outside candidate, or an item marked not runnable.",
        "Admit the item first, or name another.",
    ),
    _refusal(
        "NAME_NOT_GRANTED",
        (),
        "A ref names an item the workflow's owner holds no grant on.",
        "Ask for a grant, or name another item.",
    ),
    _refusal(
        "NAME_RETIRED",
        ("retired", "revoked"),
        "A ref names an item that is retired or revoked.",
        "Name an active version.",
    ),
    _refusal(
        "NAME_NOT_IN_LOCK",
        (),
        "In `locked` mode, a ref names nothing the lock holds as written.",
        "Name an entry the lock holds, or check the manifest again.",
    ),
    _refusal(
        "ENVIRONMENT_WIDENED",
        SETTING_REASONS,
        "An authority setting is wider than what the stage or the workflow inherits.",
        "Narrow the value, or change the inherited layer.",
    ),
    _refusal(
        "PLANNER_GRAPH_TOO_WIDE",
        ("capabilities", "approval_policy", "grants"),
        "A planner stage's graph holds more authority than the stage that hosts it.",
        "Narrow the value.",
    ),
    _refusal(
        "CONTENT_TYPE_INVALID",
        ("key", "contract_profile"),
        "The output content type or profile is incompatible.",
        "Use an admitted card and a compatible profile.",
    ),
    _refusal(
        "PROFILE_LOOSENED",
        (
            "form",
            "schema",
            "media_type",
            "max_bytes",
            "required",
            "checks",
            "requires",
            "facts",
            "digest",
        ),
        "An output contract loosens its contract profile.",
        "Remove the author's value, or tighten it.",
    ),
    _refusal(
        "SCHEMA_OUTSIDE_DIALECT",
        (),
        "A schema uses a keyword outside the dialect of section 5.7.",
        "Write the schema inside the dialect.",
    ),
    _refusal(
        "CHECK_NO_RUNNER",
        ("no_runner", "no_tests"),
        "A check has no runner, or no known-good and known-bad sample.",
        "Name a version of the check that has them, or remove the check.",
    ),
    _refusal(
        "EDGE_NOT_RECEIVABLE",
        (),
        "No placement of an edge's output is workable on the consumer's provider.",
        "Place it as a file, bind a part with `select`, raise the budget, add a condense stage, "
        "or use another provider.",
    ),
    _refusal(
        "PLACEMENT_NOT_ALLOWED",
        ("does_not_fit", "provider_cannot"),
        "An author's placement cannot hold on the consumer's provider.",
        "Remove the placement, so that the fixed rule places the input.",
    ),
    _refusal(
        "CELL_NOT_QUALIFIED",
        PROOF_STATES,
        "A cell a stage relies on is below `qualified` at its provider's pin.",
        "Run `workflow_fit` on the stage to see which providers pass.",
    ),
    _refusal(
        "GUARANTEE_ABSENT",
        ("not_in_table", "not_at_pin"),
        "A guarantee a stage needs is absent on its provider, and Mission Control does not "
        "enforce it another way.",
        "Run `workflow_fit` on the stage to see which providers pass.",
    ),
    _refusal(
        "EXPRESSION_INVALID",
        ("parse", "type", "not_boolean", "function"),
        "An expression does not parse, does not type-check, is not boolean, or calls a function "
        "the Expression evaluator does not list.",
        "Rewrite the condition.",
    ),
    _refusal(
        "EXPRESSION_TOO_COSTLY",
        ("length", "nodes", "depth"),
        "An expression is longer, larger or deeper than its bounds.",
        "Split the condition, or declare a fact that carries the computed value.",
    ),
    _refusal(
        "FACT_UNKNOWN",
        (),
        "An expression reads a name that is not a fact of its place.",
        "Read a declared fact, or declare one on the output.",
    ),
    _refusal(
        "INCOMPLETE",
        ("slot_unfilled", "output_missing", "value_missing"),
        "In `locked` mode, something is left open.",
        "Do what the open item says.",
    ),
    _refusal(
        "LOCK_NOT_FOUND",
        (),
        "Submit the workflow names a lock no passing check of this workflow holds.",
        "Check the manifest, and send the lock its reply returns.",
    ),
    _refusal(
        "LOCK_REVISION_MISMATCH",
        (),
        "The bytes sent are not the bytes the lock was checked with.",
        "Send the bytes that were checked, or check these bytes and send their lock.",
    ),
    _refusal(
        "CATALOG_MOVED",
        (),
        "An entry of the lock no longer names its locked version, or may no longer be used.",
        "Check the manifest again; a new draft check makes a new lock.",
    ),
    _refusal(
        "WORLD_UNAVAILABLE",
        ("catalog", "provider_table", "lookup", "changing"),
        "The catalog, the Provider table or a lookup could not be read at one generation.",
        "Nothing: the act is repeated before an agent sees it.",
    ),
    _open("SLOT_UNFILLED", "A template slot is not filled.", "Fill the slot."),
    _open(
        "OUTPUT_MISSING", "A stage whose kind needs an output declares none.", "Declare an output."
    ),
    _open(
        "VALUE_MISSING",
        "No layer gives a value a pass needs.",
        "Write the value, or name a profile layer that gives it.",
    ),
    _warning(
        "EXPERIENCE_MISSING",
        ("absent",),
        "An experience a stage uses is absent on its provider.",
        "Run `workflow_fit` on the stage, if the experience matters.",
    ),
    _warning(
        "CELL_NOT_STABLE",
        UNSTABLE,
        "A guarantee or a planned placement rests on a cell that is not generally available.",
        "Nothing; a launch policy may refuse it.",
    ),
    _warning(
        "FORECAST_UNAVAILABLE",
        (),
        "No forecast was made: this release has no Window composer yet (NoWindowComposer), so"
        " every check returns this warning.",
        "Nothing to fix in the manifest; the lock is still returned and launch does not need it.",
    ),
)

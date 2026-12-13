"""The refusal codes of steering and controlling a run, and of a person's acts (U23, decision 12).

Before U23 these failures were successful replies whose receipt said `invalid`, `unavailable`,
`MCF02` and so on: HTTP 200, exit 0, no code and no fix. Each is now one of these codes, made by
`application/control/receipt_refusals.py` from the state the service or its contract function
found, with that state as the reason where it adds something. Their texts name no operation.
"""

from mission_control.domain.engine.compiler.compile_types import CodeEntry

CONTROL_OWNER = "Run control"

TARGET_UNAVAILABLE = CodeEntry(
    code="TARGET_UNAVAILABLE",
    list="refusal",
    owner=CONTROL_OWNER,
    reasons=("scope_unavailable", "action_unavailable", "ineligible", "not_approved"),
    kind="fixable",
    retry_safe=False,
    # One answer for "absent" and "not yours", on purpose: another tenant's or person's things
    # are not revealed.
    meaning=(
        "It names nothing you may act on: it does not exist, has ended, or your grant does not "
        "reach it."
    ),
    what_to_change="Read what you may act on again and name it as that read shows it.",
)

TARGET_CHANGED = CodeEntry(
    code="TARGET_CHANGED",
    list="refusal",
    owner=CONTROL_OWNER,
    reasons=(
        "stale",
        "stale_generation",
        "stale_display",
        "stale_frontier",
        "stale_head",
        "stale_plan",
        "stale_review",
        "already_decided",
        "stale_or_ineligible",
    ),
    kind="fixable",
    retry_safe=False,
    meaning="It changed since it was read.",
    what_to_change="Read it again and send the act with what you read.",
)

CONTENT_CONFLICT = CodeEntry(
    code="CONTENT_CONFLICT",
    list="refusal",
    owner=CONTROL_OWNER,
    reasons=(),
    kind="fixable",
    retry_safe=False,
    meaning="This id or ref already names different content.",
    what_to_change=("Send the same content again to repeat the act, or a new id for new content."),
)

ACT_INVALID = CodeEntry(
    code="ACT_INVALID",
    list="refusal",
    owner=CONTROL_OWNER,
    reasons=(
        "target",
        "payload",
        "unsupported_target",
        "data_base64",
        "size",
        "configuration",
        "value",
        "hash",
        "choice",
        "not_offered",
        "decision",
        "wrong_subject",
        "rewind_required",
        "variants",
        "destinations",
        "wrong_diff",
        "through",
        "not_signed_on_page",
    ),
    kind="fixable",
    retry_safe=False,
    meaning="The act's values break a rule of its kind.",
    what_to_change="Change the values the refusal names, as the operation's reference describes.",
)

FORK_POINT_UNAVAILABLE = CodeEntry(
    code="FORK_POINT_UNAVAILABLE",
    list="refusal",
    owner=CONTROL_OWNER,
    reasons=("source_published", "effect_already_started"),
    kind="fixable",
    retry_safe=False,
    meaning=(
        "The fork point is gone, its line already published, or an effect after it already started."
    ),
    what_to_change="Fork from another point the run's record still shows.",
)

TAKEOVER_UNAVAILABLE = CodeEntry(
    code="TAKEOVER_UNAVAILABLE",
    list="refusal",
    owner=CONTROL_OWNER,
    reasons=("no_notebook",),
    kind="needs_person",
    retry_safe=False,
    meaning=(
        "The workspace cannot be taken over or returned now: the run stopped, another person "
        "holds it, or it is no longer live."
    ),
    what_to_change="Read the workspace's transfer again; a person continues from what it shows.",
)

REJUDGE_REQUIRED = CodeEntry(
    code="REJUDGE_REQUIRED",
    list="refusal",
    owner=CONTROL_OWNER,
    reasons=("contract",),
    kind="needs_person",
    retry_safe=False,
    meaning=("The output's contract changed; it must be judged again before it can be edited."),
    what_to_change="Ask for the output to be judged again, then edit the judged revision.",
)

FUNDING_REQUIRED = CodeEntry(
    code="FUNDING_REQUIRED",
    list="refusal",
    owner=CONTROL_OWNER,
    reasons=("not_payer", "pending_authority_required", "allocation_in_use", "budget_wait"),
    kind="needs_person",
    retry_safe=False,
    meaning="The act needs money or authority its sponsor has not given.",
    what_to_change=(
        "The sponsor approves the lines, or raises their money policy, then sends the act again."
    ),
)

CONTROL_CODES = (
    TARGET_UNAVAILABLE,
    TARGET_CHANGED,
    CONTENT_CONFLICT,
    ACT_INVALID,
    FORK_POINT_UNAVAILABLE,
    TAKEOVER_UNAVAILABLE,
    REJUDGE_REQUIRED,
    FUNDING_REQUIRED,
)

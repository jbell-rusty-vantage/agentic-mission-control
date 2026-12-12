"""The refusal codes of Launch (04, 7.7), and of publishing an approved workflow (12, 6)."""

from mission_control.domain.engine.compiler.compile_types import CodeEntry

LAUNCH_CODES = (
    CodeEntry(
        code="APPROVAL_REQUIRED",
        list="refusal",
        owner="Launch gate",
        reasons=("pending", "no_approval"),
        kind="needs_person",
        retry_safe=False,
        meaning="No approval or rule lets this effective run configuration start.",
        what_to_change=(
            "Ask a person to approve it with the operation approve, then send start again."
        ),
    ),
    CodeEntry(
        code="SPONSOR_POLICY_REQUIRED",
        list="refusal",
        owner="Launch gate",
        reasons=("missing", "allocation_refused"),
        kind="needs_person",
        retry_safe=False,
        meaning=(
            "The run has a money ceiling, and its sponsor has no money policy, or the policy has "
            "no room left for this ceiling beside the sponsor's other open runs."
        ),
        what_to_change=(
            "The sponsor sets or raises their policy with configure_run_budget_policy, then "
            "sends start again."
        ),
    ),
    CodeEntry(
        code="APPROVAL_NOT_PENDING",
        list="refusal",
        owner="Launch gate",
        reasons=("answered", "unknown"),
        kind="fixable",
        retry_safe=False,
        meaning="The approval was already answered, or no approval of that id is in your tenant.",
        what_to_change="Read the approval with show_approval; the first answer stands.",
    ),
    CodeEntry(
        code="APPROVAL_USED",
        list="refusal",
        owner="Launch gate",
        reasons=(),
        kind="fixable",
        retry_safe=False,
        meaning="The approval for one start was already used by its run's start.",
        what_to_change="Submit the workflow again for a new run and a new approval.",
    ),
    CodeEntry(
        code="APPROVAL_LAPSED",
        list="refusal",
        owner="Launch gate",
        reasons=("unanswered", "unused"),
        kind="fixable",
        retry_safe=False,
        meaning="The approval lapsed before it was answered or used.",
        what_to_change="Submit the workflow again; a new run gets a new approval.",
    ),
    CodeEntry(
        code="APPROVAL_REVOKED",
        list="refusal",
        owner="Launch gate",
        reasons=("declined", "revoked"),
        kind="needs_person",
        retry_safe=False,
        meaning="A person answered no to the approval, or revoked it.",
        what_to_change=(
            "Ask the person what to change, change the manifest, check it and submit again."
        ),
    ),
    CodeEntry(
        code="CONFIGURATION_MISMATCH",
        list="refusal",
        owner="Launch gate",
        reasons=("configuration", "plan"),
        kind="fixable",
        retry_safe=False,
        meaning=(
            "The approval is for another configuration or another launch plan than the one named."
        ),
        what_to_change="Read the run's launch plan again and answer the hash it shows.",
    ),
    CodeEntry(
        code="RUN_NOT_PENDING",
        list="refusal",
        owner="Launch gate",
        reasons=("ended", "unknown"),
        kind="fixable",
        retry_safe=False,
        meaning="The run cannot be started: it has ended, or no run of that id is in your tenant.",
        what_to_change="Submit the workflow again for a new run.",
    ),
    CodeEntry(
        code="INPUTS_INVALID",
        list="refusal",
        owner="Launch gate",
        reasons=("missing", "unknown", "schema", "too_large"),
        kind="fixable",
        retry_safe=False,
        meaning="The inputs given do not match the inputs the workflow declares.",
        what_to_change=(
            "Give a value for each required input the workflow declares, and no other name."
        ),
    ),
)

# The refusals of publishing a workflow (12, 6) that compare the request with the approved run.
# Owned by the service, as "Launch gate" is: a specification key as owner would put them in the
# compile family. Their texts name no operation, so the rename leaves them as they are.
PUBLISH_CODES = (
    CodeEntry(
        code="WORKFLOW_NAME_MISMATCH",
        list="refusal",
        owner="Workflow publisher",
        reasons=(),
        kind="fixable",
        retry_safe=False,
        meaning="The ref names another workflow than the one the approved run is of.",
        what_to_change="Publish at `workflow:<the approved workflow's key>@<version>`.",
    ),
    CodeEntry(
        code="WORKFLOW_MANIFEST_MISMATCH",
        list="refusal",
        owner="Workflow publisher",
        reasons=(),
        kind="fixable",
        retry_safe=False,
        meaning="The manifest sent is not the approved run's manifest, byte for byte.",
        what_to_change="Send the manifest text the run was submitted with, unchanged, or none.",
    ),
)

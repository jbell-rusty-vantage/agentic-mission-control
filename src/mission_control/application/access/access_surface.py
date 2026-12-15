"""Access: who may do what, with which secrets and hosts.

The question this domain answers: "Who may do what, with which secrets and hosts?" A key never
enters a sandbox or a context window: agents may LIST secret names, never read a value.

  acts for a person   access_request (an agent stages an act for a person to confirm),
                      access_act_show (the person reads it)
  secrets             access_secret_put, access_secret_list, access_secret_archive
  hosts               access_host_ceiling_set, access_host_ceiling_show
  rights              access_workflow_right (read / review / steer on one workflow),
                      access_record_grant (who may read a run's record),
                      access_revoke_principal (cut off a credential)

`access_request` names another operation in its `operation` field. That field is one of the
places an operation's name is stored (it is written to the table `person_page_act`), so it
matters to the rename: see design/OPERATION-IDENTITY.md.
"""

from collections.abc import Mapping

from mission_control.application.access.secrets import (
    MAX_PAGE,
    MAX_VALUE,
    MIN_VALUE,
    ArchiveSecretReply,
    HostCeilingReply,
    ListSecretsReply,
    ListSecretsRequest,
    PutSecretReply,
    PutSecretRequest,
    SecretNameRequest,
    SetHostCeilingRequest,
    ShowHostCeilingRequest,
)
from mission_control.application.people.page_acts import (
    ActLookup,
    ActRequest,
    LaunchDelegationRequest,
    PersonReply,
    RightRequest,
)
from mission_control.application.record.record_stream import RecordGrantRequest, RecordReply
from mission_control.domain.json_value import JsonValue
from mission_control.domain.launch.launch_types import RevokePrincipalReply, RevokePrincipalRequest
from mission_control.domain.record.entry_address import MAX_READ_ADDRESS
from mission_control.domain.sandbox.sandbox_rules import (
    MAX_CEILING_HOSTS,
    MAX_SECRET_HOSTS,
    SECRET_NAME,
)
from mission_control.domain.surface.constraints import Length, Pattern, Range
from mission_control.domain.surface.edge_types import PrincipalKind, Surface
from mission_control.domain.surface.operation_spec import (
    Completion,
    Example,
    OperationSpec,
    Paging,
    Rendered,
    Repeat,
)
from mission_control.domain.surface.receipt_render import make_receipt_renderer

FEATURES = ("mc.sandbox-environment", "mc.sandbox-lab")

# The limits the access specs declare (U14). The edge refuses a value outside them.
# A secret's name: the sandbox rules' own grammar, so the edge and the store cannot disagree.
SECRET_NAME_LIMIT = Pattern(SECRET_NAME.removeprefix("^").removesuffix("$"), "a secret's name")
# A secret value is sealed as one line.
ONE_LINE = Pattern(r"[^\r\n]*", "one line (no line breaks)")
# An act an agent may stage names an operation, as the registry spells one.
OPERATION_NAME_LIMIT = Pattern(r"[a-z][a-z0-9_]{0,39}", "an operation's name")
PEOPLE = ("mc.human-review",)
PEOPLE_AND_AGENTS: frozenset[PrincipalKind] = frozenset({"person", "agent"})
PERSON: frozenset[PrincipalKind] = frozenset({"person"})
ALL: frozenset[Surface] = frozenset({"api", "cli", "mcp"})
# Keep the rendered preview short even when the configured ceiling is large.
DISPLAY_HOSTS = 20


def render_secret_list(reply: ListSecretsReply) -> Rendered:
    """Summarize secret names, states and hosts, and show the next page when present."""
    lines = tuple(
        f"{secret.name:<28} {secret.state:<9} hosts: {', '.join(secret.hosts) or '-'}"
        for secret in reply.secrets
    )
    next_calls = (f"access_secret_list after={reply.page.next}",) if reply.page.next else ()
    return Rendered(f"{len(reply.secrets)} secret(s); values are never shown", lines, next_calls)


def render_secret_put(reply: PutSecretReply) -> Rendered:
    """Report which secret changed and where it may be sent."""
    headline = (
        f"Stored secret {reply.name}" if reply.created else f"Replaced the value of {reply.name}"
    )
    return Rendered(headline, (f"usable at: {', '.join(reply.hosts)}",), ("access_secret_list",))


def render_secret_archived(reply: ArchiveSecretReply) -> Rendered:
    """Report the archive state of the named secret."""
    return Rendered(
        f"Secret {reply.name}: {reply.state}",
        ("its value is purged; running work loses it at its next boundary",),
        ("access_secret_list",),
    )


def render_ceiling(reply: HostCeilingReply) -> Rendered:
    """Summarize the number of hosts and show a bounded preview."""
    if reply.hosts == ("*",):
        return Rendered("Host ceiling: every public host")
    return Rendered(f"Host ceiling: {len(reply.hosts)} host(s)", reply.hosts[:DISPLAY_HOSTS])


def render_revoked(reply: RevokePrincipalReply) -> Rendered:
    """Report the principal and its revocation time if it was found."""
    if not reply.found:
        return Rendered(f"No principal {reply.principal_id} in your tenant (nothing was changed)")
    return Rendered(
        f"Principal {reply.principal_id} revoked",
        (
            f"at {reply.revoked_at:%Y-%m-%d %H:%M} UTC" if reply.revoked_at else "",
            "its credentials are refused from the next request",
        ),
    )


def follow_act(receipt: Mapping[str, JsonValue]) -> tuple[str, ...]:
    """Point the person to the staged act."""
    return (f"access_act_show id={receipt.get('id', '<id>')}  (the person)",)


# Acts staged for people.

ACCESS_REQUEST = OperationSpec(
    name="access_request",
    title="Ask a person to do an act",
    today="request_act",
    mode="act",
    request=ActRequest,
    reply=PersonReply,
    callers=PEOPLE_AND_AGENTS,
    surfaces=frozenset({"api", "cli", "mcp", "page"}),
    summary="Prepare an exact operation for the represented person to inspect and confirm.",
    use_when="You need something only a person may do (approve a launch, resolve a review).",
    field_notes={
        "operation": "The person-only operation to stage, by its name.",
        "fields": "That operation's request fields, exactly as the person should confirm them.",
    },
    constraints={
        "operation": (OPERATION_NAME_LIMIT,),
    },
    effect="writes",
    refuses=("ACT_INVALID", "CONTENT_CONFLICT"),
    render=make_receipt_renderer("Staged for a person", follow_act),
    resource=("operation", "operation"),
    stores=("functions.person_act",),
    repeat=Repeat(
        "request_id",
        "The same staged act. The same request id with other fields answers the state `conflict`.",
    ),
    completion=Completion(
        "later",
        ("access_act_show",),
        "Nothing has been done yet. The person opens the page, reads the exact "
        "fields and signs with a passkey; the staged act lapses after 24 hours.",
    ),
    features=PEOPLE,
    examples=(
        Example(
            "Ask the person to approve a launch",
            {
                "operation": "launch_approve",
                "fields": {
                    "approval_id": "5d0e7a42-1c3b-4e8f-a6d2-9b1f0c2e3d44",
                    "answer": "yes",
                    "configuration_hash": "sha256:" + "c3d9" * 16,
                    "plan_hash": "sha256:" + "71fe" * 16,
                    "renderer_version": 1,
                },
            },
            after=("launch_submit",),
        ),
    ),
)

ACCESS_ACT_SHOW = OperationSpec(
    name="access_act_show",
    title="Read an act staged for you",
    today="show_act",
    mode="read",
    request=ActLookup,
    reply=PersonReply,
    callers=PERSON,
    person_only=True,
    surfaces=frozenset({"api", "page"}),
    summary="Read the signed-in person's pending action and its original result.",
    field_notes={"id": "The staged act, as access_request returned it."},
    effect="reads",
    refuses=("TARGET_UNAVAILABLE",),
    render=make_receipt_renderer("Staged act"),
    resource=("staged_act", "id"),
    stores=("functions.person_act",),
    features=PEOPLE,
)

# ---------------------------------------------------------------- secrets

ACCESS_SECRET_PUT = OperationSpec(
    name="access_secret_put",
    title="Store a secret",
    today="put_secret",
    mode="act",
    request=PutSecretRequest,
    reply=PutSecretReply,
    callers=PERSON,
    person_only=True,
    needs=("owner",),
    surfaces=frozenset({"api", "cli"}),  # never MCP: a value is never typed where a model reads
    summary="Store a secret of the tenant by name, with the hosts it may be sent to. The value is "
    "sealed and never returned.",
    field_notes={
        "name": "The secret's name, e.g. tavily_api_key.",
        "value": "The value. The CLI reads it from standard input or a file, never an argument.",
        "hosts": "The hosts the value may be sent to, e.g. api.tavily.com.",
    },
    constraints={
        "name": (SECRET_NAME_LIMIT,),
        "value": (Length(MIN_VALUE, MAX_VALUE), ONE_LINE),
        "hosts": (Length(1, MAX_SECRET_HOSTS, "items"),),
    },
    effect="writes",
    refuses=("SECRET_INVALID",),
    render=render_secret_put,
    resource=("secret", "name"),
    stores=("functions.put_secret", "internal.write_audit_row"),
    repeat=Repeat(
        "content",
        "The value is replaced by the same value; `created` is false the second time.",
        verified=False,
    ),
    features=FEATURES,
    examples=(
        Example(
            "A value that is too short is refused at the edge",
            {"name": "tavily_api_key", "value": "short", "hosts": ["api.tavily.com"]},
            expect="REQUEST_INVALID",
            offline=True,
        ),
        Example(
            "A person who is not the tenant's owner is refused at the edge",
            {
                "name": "tavily_api_key",
                "value": "tvly-0123456789abcdef",
                "hosts": ["api.tavily.com"],
            },
            expect="PERSON_ONLY",
            offline=True,
            caller="person",
        ),
    ),
)

ACCESS_SECRET_LIST = OperationSpec(
    name="access_secret_list",
    title="List secrets (names only)",
    today="list_secrets",
    mode="read",
    request=ListSecretsRequest,
    reply=ListSecretsReply,
    callers=PEOPLE_AND_AGENTS,
    surfaces=ALL,
    summary="List the tenant's secrets by name, a page at a time, with their states and hosts. "
    "No value is ever shown.",
    use_when="Checking a model key or MCP header secret exists before composing.",
    field_notes={
        "after": "The previous reply's `next` (a secret's name).",
        "limit": "Names per page.",
    },
    constraints={
        "limit": (Range(1, MAX_PAGE),),
        "after": (SECRET_NAME_LIMIT,),
    },
    effect="reads",
    bounded_by=("limit",),
    paging=Paging("page", "request `limit` (1-100) and `after` (a name); reply `page`", True),
    render=render_secret_list,
    stores=("reads.list_secrets",),
    features=FEATURES,
    examples=(
        Example("Which secrets exist?", {"limit": 25}),
        Example(
            "A page size above the limit is refused at the edge",
            {"limit": 1000},
            expect="REQUEST_INVALID",
            offline=True,
        ),
    ),
)

ACCESS_SECRET_ARCHIVE = OperationSpec(
    name="access_secret_archive",
    title="Archive a secret",
    today="archive_secret",
    mode="act",
    request=SecretNameRequest,
    reply=ArchiveSecretReply,
    callers=PERSON,
    person_only=True,
    needs=("owner",),
    surfaces=ALL,
    summary="Archive a secret: its value is purged and its name kept. It stops working at the "
    "next boundary.",
    field_notes={"name": "The secret's name."},
    constraints={
        "name": (SECRET_NAME_LIMIT,),
    },
    effect="destructive",
    refuses=("SECRET_INVALID", "SECRET_NOT_FOUND"),
    render=render_secret_archived,
    resource=("secret", "name"),
    stores=("functions.archive_secret", "internal.write_audit_row"),
    repeat=Repeat("state", "An archived secret stays archived.", verified=False),
    features=FEATURES,
)

# ---------------------------------------------------------------- hosts

ACCESS_HOST_CEILING_SET = OperationSpec(
    name="access_host_ceiling_set",
    title="Set the host ceiling",
    today="set_host_ceiling",
    mode="act",
    request=SetHostCeilingRequest,
    reply=HostCeilingReply,
    callers=PERSON,
    person_only=True,
    needs=("owner",),
    surfaces=ALL,
    summary="Set the tenant's host ceiling: the hosts no grant may pass, or `*` for every public "
    "host.",
    field_notes={"hosts": "The allowed hosts, or the single entry `*`."},
    constraints={
        "hosts": (Length(0, MAX_CEILING_HOSTS, "items"),),
    },
    effect="writes",
    refuses=("HOST_CEILING_INVALID",),
    render=render_ceiling,
    stores=("functions.set_host_ceiling", "internal.write_audit_row"),
    repeat=Repeat("content", "The same ceiling again.", verified=False),
    features=FEATURES,
)

ACCESS_HOST_CEILING_SHOW = OperationSpec(
    name="access_host_ceiling_show",
    title="Show the host ceiling",
    today="show_host_ceiling",
    mode="read",
    request=ShowHostCeilingRequest,
    reply=HostCeilingReply,
    callers=PEOPLE_AND_AGENTS,
    surfaces=ALL,
    summary="Show the tenant's host ceiling.",
    use_when="A compile refused a host: this shows what the tenant allows at most.",
    effect="reads",
    render=render_ceiling,
    stores=("reads.show_host_ceiling",),
    features=FEATURES,
    examples=(
        Example(
            "Which hosts may anything reach?",
            {},
            reply=lambda: HostCeilingReply(hosts=("api.tavily.com", "api.anthropic.com")),
        ),
    ),
)

# ---------------------------------------------------------------- rights

ACCESS_LAUNCH_DELEGATION = OperationSpec(
    name="access_launch_delegation",
    title="Enable or revoke uncapped paid starts for one agent",
    status="new",
    mode="act",
    request=LaunchDelegationRequest,
    reply=PersonReply,
    callers=PERSON,
    person_only=True,
    needs=("fresh_passkey",),
    signed_on_page=True,
    surfaces=frozenset({"page"}),
    summary="Allow unlimited starts on new seals for 24 hours or revoke future starts.",
    field_notes={
        "agent": "The exact agent principal.",
        "agent_name": "The local agent name, checked against the principal.",
        "action": "Allow uncapped paid runs for 24 hours or revoke future starts.",
        "expected_version": "Current policy version, zero for the first grant.",
    },
    constraints={"expected_version": (Range(0, 2147483646),), "agent_name": (Length(1, 32),)},
    effect="writes",
    refuses=("TARGET_UNAVAILABLE", "CONTENT_CONFLICT"),
    render=make_receipt_renderer("Launch delegation"),
    resource=("principal", "agent"),
    stores=("functions.set_launch_delegation",),
    repeat=Repeat("state", "The same signed act returns its original receipt.", verified=False),
    features=PEOPLE,
)

ACCESS_WORKFLOW_RIGHT = OperationSpec(
    name="access_workflow_right",
    title="Give or take a right on a workflow",
    today="change_workflow_right",
    mode="act",
    request=RightRequest,
    reply=PersonReply,
    callers=PERSON,
    person_only=True,
    needs=("fresh_passkey",),
    signed_on_page=True,
    surfaces=frozenset({"page"}),
    summary="Change one person's review, read or steer right on the displayed workflow.",
    field_notes={
        "workflow_id": "The workflow.",
        "person": "The person whose right changes.",
        "right": "read, review or steer.",
        "enabled": "true to give the right, false to take it away.",
    },
    effect="writes",
    refuses=("TARGET_UNAVAILABLE",),
    render=make_receipt_renderer("Workflow right"),
    resource=("workflow", "workflow_id"),
    stores=("functions.change_workflow_right",),
    repeat=Repeat("state", "The right is already as asked.", verified=False),
    features=PEOPLE,
)

ACCESS_RECORD_GRANT = OperationSpec(
    name="access_record_grant",
    title="Let someone read a run's record",
    today="set_record_grant",
    mode="act",
    request=RecordGrantRequest,
    reply=RecordReply,
    callers=PERSON,
    person_only=True,
    needs=("self",),
    optional_page_signature=True,
    surfaces=frozenset({"api", "cli", "page"}),
    summary="Grant or revoke a reader's live subtree or finished-run archive.",
    field_notes={
        "run_id": "The run.",
        "reader": "The principal who may read (a person or an agent).",
        "prefix": "The part of the run they may read; empty means all of it.",
        "enabled": "true to grant, false to revoke.",
        "purpose": "live: while it runs. archive: the finished run as a record source.",
    },
    constraints={
        "prefix": (Length(0, MAX_READ_ADDRESS),),
    },
    effect="writes",
    refuses=("ADDRESS_INVALID", "TARGET_UNAVAILABLE"),
    render=make_receipt_renderer("Record grant"),
    resource=("run", "run_id"),
    stores=("functions.set_record_grant",),
    repeat=Repeat("state", "The grant is already as asked.", verified=False),
    features=("mc.observe-explain",),
    examples=(
        Example(
            "Let a watching agent read a run's record",
            {
                "run_id": "0b6f2c1e-58a4-4f2b-9d53-0f6f3c1f7a10",
                "reader": "6a1f0c2e-3d44-4e8f-a6d2-5d0e7a429b1f",
                "prefix": "",
                "enabled": True,
                "purpose": "live",
            },
            after=("launch_submit",),
        ),
    ),
)

ACCESS_REVOKE_PRINCIPAL = OperationSpec(
    name="access_revoke_principal",
    title="Revoke a principal",
    today="revoke_principal",
    mode="act",
    request=RevokePrincipalRequest,
    reply=RevokePrincipalReply,
    callers=PERSON,
    person_only=True,
    surfaces=ALL,
    summary="Cut off a principal's credentials for subsequent requests.",
    field_notes={"principal_id": "The principal (an agent, a service or a person) to cut off."},
    effect="destructive",
    render=render_revoked,
    resource=("principal", "principal_id"),
    stores=("functions.revoke_principal", "internal.write_audit_row"),
    repeat=Repeat(
        "state",
        "A revoked principal stays revoked; the reply gives the first time.",
        verified=False,
    ),
    features=("mc.mission-compose-launch",),
)

SPECS = (
    ACCESS_REQUEST,
    ACCESS_ACT_SHOW,
    ACCESS_SECRET_PUT,
    ACCESS_SECRET_LIST,
    ACCESS_SECRET_ARCHIVE,
    ACCESS_HOST_CEILING_SET,
    ACCESS_HOST_CEILING_SHOW,
    ACCESS_LAUNCH_DELEGATION,
    ACCESS_WORKFLOW_RIGHT,
    ACCESS_RECORD_GRANT,
    ACCESS_REVOKE_PRINCIPAL,
)

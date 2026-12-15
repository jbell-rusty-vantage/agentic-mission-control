"""Bind the access specs to the services that serve them at the API edge."""

from mission_control.application.access.access_surface import SPECS
from mission_control.application.access.acts import PersonActs
from mission_control.application.access.principals import Principals
from mission_control.application.access.record_grants import RecordGrants
from mission_control.application.access.secrets import (
    ArchiveSecretReply,
    HostCeilingReply,
    ListSecretsReply,
    ListSecretsRequest,
    PutSecretReply,
    PutSecretRequest,
    SecretNameRequest,
    SetHostCeilingRequest,
    ShowHostCeilingRequest,
    TenantSecrets,
)
from mission_control.application.people.page_acts import (
    ActLookup,
    ActRequest,
    LaunchDelegationRequest,
    PersonReply,
    RightRequest,
)
from mission_control.application.record.record_stream import RecordGrantRequest, RecordReply
from mission_control.domain.launch.launch_types import RevokePrincipalReply, RevokePrincipalRequest
from mission_control.domain.surface.edge_types import CallContext, Refusal
from mission_control.domain.surface.operation_spec import Domain


class AccessHandlers:
    """Connect each access operation to its service."""

    def __init__(
        self, secrets: TenantSecrets, acts: PersonActs, grants: RecordGrants, principals: Principals
    ) -> None:
        self.secrets = secrets
        self.acts = acts
        self.grants = grants
        self.principals = principals

    async def access_request(self, call: CallContext, request: ActRequest) -> PersonReply | Refusal:
        """Stage a request for the represented person."""
        return await self.acts.request(call, request)

    async def access_act_show(self, call: CallContext, request: ActLookup) -> PersonReply | Refusal:
        """Read a staged act for the signed-in person."""
        return await self.acts.show(call, request)

    async def access_launch_delegation(
        self, call: CallContext, request: LaunchDelegationRequest
    ) -> PersonReply | Refusal:
        """Enable or revoke the displayed agent's launch authority."""
        return await self.acts.change_launch_delegation(call, request)

    async def access_workflow_right(
        self, call: CallContext, request: RightRequest
    ) -> PersonReply | Refusal:
        """Change one right on the selected workflow."""
        return await self.acts.change_workflow_right(call, request)

    async def access_secret_put(
        self, call: CallContext, request: PutSecretRequest
    ) -> PutSecretReply | Refusal:
        """Store a secret with its allowed hosts."""
        return await self.secrets.put(call, request)

    async def access_secret_list(
        self, call: CallContext, request: ListSecretsRequest
    ) -> ListSecretsReply | Refusal:
        """Read one page of secret metadata."""
        return await self.secrets.list_page(call, request)

    async def access_secret_archive(
        self, call: CallContext, request: SecretNameRequest
    ) -> ArchiveSecretReply | Refusal:
        """Archive a secret by name."""
        return await self.secrets.archive(call, request)

    async def access_host_ceiling_set(
        self, call: CallContext, request: SetHostCeilingRequest
    ) -> HostCeilingReply | Refusal:
        """Set the tenant host ceiling."""
        return await self.secrets.set_ceiling(call, request)

    async def access_host_ceiling_show(
        self, call: CallContext, request: ShowHostCeilingRequest
    ) -> HostCeilingReply:
        """Read the tenant host ceiling."""
        return await self.secrets.show_ceiling(call, request)

    async def access_record_grant(
        self, call: CallContext, request: RecordGrantRequest
    ) -> RecordReply | Refusal:
        """Change a readerÃƒÂ¢Ã¢â€šÂ¬Ã¢â€žÂ¢s grant on the record."""
        return await self.grants.change(call, request)

    async def access_revoke_principal(
        self, call: CallContext, request: RevokePrincipalRequest
    ) -> RevokePrincipalReply:
        """Revoke credentials for the named principal."""
        return await self.principals.revoke(call, request)


ACTS = "mission_control.application.access.acts:PersonActs."
SECRETS = "mission_control.application.access.secrets:TenantSecrets."
GRANTS = "mission_control.application.access.record_grants:RecordGrants."
PRINCIPALS = "mission_control.application.access.principals:Principals."

DOMAIN = Domain(
    name="access",
    title="Access: people, grants and credentials",
    question="Who may do what, with which secrets and hosts?",
    specs=SPECS,
    handlers=AccessHandlers,
    services={
        "access_request": ACTS + "request",
        "access_act_show": ACTS + "show",
        "access_launch_delegation": ACTS + "change_launch_delegation",
        "access_workflow_right": ACTS + "change_workflow_right",
        "access_secret_put": SECRETS + "put",
        "access_secret_list": SECRETS + "list_page",
        "access_secret_archive": SECRETS + "archive",
        "access_host_ceiling_set": SECRETS + "set_ceiling",
        "access_host_ceiling_show": SECRETS + "show_ceiling",
        "access_record_grant": GRANTS + "change",
        "access_revoke_principal": PRINCIPALS + "revoke",
    },
)

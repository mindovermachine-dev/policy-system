"""Invitations: PS Service's own Authentik invitation-stage integration.

Creates Authentik invitations on behalf of the `invite_user` MCP tool, and the first owner's passkey
link for the operator command `ps_service.invitations.owner_link`. Both use PS Service's own
configured service credential (`PS_AUTHENTIK_API_TOKEN`/`PS_AUTHENTIK_BASE_URL`) -- never a
caller-supplied token. Named for what the component does, not the vendor it calls; see the
`ps.service.invitations` row of the component list in
`docs/content/development/architecture/components/index.md`.

Re-exports the audited orchestration (`invite_user_audited`), the raw call (`create_invitation`,
`InvitationResult`, `AuthentikTransport`), the audit action (`USER_INVITE_ACTION`,
`UserInviteDetails`), the startup check (`require_authentik_credential_configured`) and the
component's errors, following the front-door convention of every other component package.
"""

from __future__ import annotations

from ps_service.invitations.audit_actions import USER_INVITE_ACTION, UserInviteDetails
from ps_service.invitations.client import AuthentikTransport, InvitationResult, create_invitation
from ps_service.invitations.errors import (
    AuthentikCredentialConfigurationError,
    AuthentikInvitationError,
)
from ps_service.invitations.service import invite_user_audited
from ps_service.invitations.startup import require_authentik_credential_configured

__all__ = [
    "USER_INVITE_ACTION",
    "AuthentikCredentialConfigurationError",
    "AuthentikInvitationError",
    "AuthentikTransport",
    "InvitationResult",
    "UserInviteDetails",
    "create_invitation",
    "invite_user_audited",
    "require_authentik_credential_configured",
]

import { openLookup, openUnknown, openWord } from 'fleet/core';
import { type MemberView, type hubApi } from 'fleet/hub-api';
import type { HeldMemberRole, InvitationChange, Member, MemberRole, PendingInvitation } from './members.domain';

const roleOf = openLookup<hubApi.Role, HeldMemberRole>(
  { pending: 'pending', guest: 'guest', contributor: 'contributor', admin: 'admin', superuser: 'superuser' },
  openUnknown,
);

export function fromMemberView(wire: MemberView): Member {
  return {
    userId: wire.user_id, username: wire.username, displayName: wire.display_name, email: wire.email,
    role: roleOf(wire.role), hubAdmin: wire.hub_admin, createdAt: wire.created_at,
    identities: wire.identities.map((identity) => ({ providerName: identity.provider_name, handle: identity.handle })),
    assignableRoles: (wire.assignable_roles ?? []).map(roleOf).filter((role): role is MemberRole => typeof role === 'string'),
    revocable: wire.revocable,
    removable: wire.removable ?? false,
    canHandTo: wire.can_hand_to ?? false,
    grants: (wire.grants ?? []).map(({ area, role, assignable_role_ids, revocable }) => ({
      area: area.project_id ?? 'tenant',
      areaName: area.slug ?? area.name ?? area.project_id ?? 'Whole tenant',
      roleId: role.role_id,
      roleName: role.name,
      assignableRoleIds: assignable_role_ids,
      revocable,
    })),
  };
}

export function toGrantRequest(roleId: string): hubApi.AreaGrantRequest {
  return { role_id: roleId };
}

const invitationState = openLookup<hubApi.InvitationState, boolean>(
  { live: true, revoked: false, expired: false, accepted: false }, () => false,
);

export function pendingInvitations(data: hubApi.InvitationListResponse): PendingInvitation[] {
  return data.invitations.filter(row => invitationState(row.state)).map(row => ({
    id: row.invitation_id, email: row.email, area: row.project_id ?? 'tenant',
    roleId: row.role_id, roleName: openWord(roleOf(row.role)),
  }));
}

export function toInvitationRequest(change: Extract<InvitationChange, { kind: 'create' }>): hubApi.InvitationCreateRequest {
  return {
    email: change.email, role_id: change.roleId,
    ...(change.area === 'tenant' ? {} : { project_id: change.area }),
  };
}

export function toMemberRoleRequest(role: MemberRole): { role: hubApi.Role } {
  return { role };
}

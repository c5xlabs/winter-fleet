import { openWord } from 'fleet/core';
import type { MemberView, hubApi } from 'fleet/hub-api';
import type { Member } from './members.domain';

/** Encode a domain fixture as a served row for transport stubs. */
export function memberWire(member: Member): MemberView {
  return {
    user_id: member.userId, username: member.username, display_name: member.displayName, email: member.email,
    role: openWord(member.role) as hubApi.Role, hub_admin: member.hubAdmin, created_at: member.createdAt,
    identities: member.identities.map((identity) => ({ provider_name: identity.providerName, handle: identity.handle })),
    assignable_roles: [...member.assignableRoles], revocable: member.revocable,
    grants: member.grants.map(grant => ({
      area: grant.area === 'tenant' ? { kind: 'tenant' } : { kind: 'project', project_id: grant.area, slug: grant.areaName },
      role: { role_id: grant.roleId, name: grant.roleName },
      assignable_role_ids: [...grant.assignableRoleIds], revocable: grant.revocable,
    })),
    removable: member.removable,
    can_hand_to: member.canHandTo,
  };
}

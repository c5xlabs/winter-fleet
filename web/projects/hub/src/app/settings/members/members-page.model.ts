import { errorMessage, openWord } from 'fleet/core';
import type { GrantChange, InvitationChange, Member, MemberGrant, MemberRole, PendingInvitation } from './members.domain';
import { can, type Session } from '../../core/auth/session.domain';
import type { Project } from '../../core/project.domain';

export interface Choice {
  readonly value: string;
  readonly label: string;
}

export function invitationKey(change: InvitationChange): string {
  return change.kind === 'edit' ? change.id : '';
}

export function invitationRows(
  invitations: readonly PendingInvitation[], roles: readonly Choice[], areas: readonly Choice[], pending: readonly InvitationChange[],
) {
  return invitations.map(invitation => {
    const change = pending.find(c => c.kind === 'edit' && c.id === invitation.id);
    const roleId = change?.roleId ?? invitation.roleId ?? roles.find(r => r.label === invitation.roleName)?.value;
    return {
      id: invitation.id, email: invitation.email, pending: !!change, roleId: roleId ?? '',
      roleName: roles.find(r => r.value === roleId)?.label ?? invitation.roleId ?? invitation.roleName,
      areaName: areas.find(a => a.value === invitation.area)?.label ?? invitation.area,
    };
  });
}

export function invitationLink(publicUrl: string | null | undefined, token: string): string {
  return new URL(`/invite/${encodeURIComponent(token)}`, publicUrl || document.baseURI).href;
}

export function managedAreas(session: Session | null | undefined, projects: readonly Pick<Project, 'project_id' | 'slug' | 'name'>[]): Choice[] {
  const areas = projects.filter(p => can(session, 'user:manage', p.project_id))
    .map(p => ({ value: p.project_id, label: p.slug }));
  if (can(session, 'user:manage')) areas.unshift({ value: 'tenant', label: 'Whole tenant' });
  return areas;
}

export function grantChoices(grant: MemberGrant, roles: readonly Choice[]): Choice[] {
  return [
    { value: grant.roleId, label: grant.roleName },
    ...roles.filter(role => role.value !== grant.roleId && grant.assignableRoleIds.includes(role.value)),
  ];
}

export function handoverChoices(members: readonly Member[], removing: Member | null): Choice[] {
  return [
    { value: '', label: 'Leave it waiting' },
    ...members.filter(m => m.canHandTo && m.userId !== removing?.userId).map(m => ({ value: m.userId, label: m.username })),
  ];
}

/** A refused membership change's message through `errorMessage` (its 422 handling included), a generic failure line
 * when it carries none, or `null` with no error. */
export function memberChangeErrorText(error: unknown): string | null {
  if (!error) return null;
  return errorMessage(error, 'Failed to change the membership.');
}

/** The user ids a membership change is in flight for, from the pending mutations' variables. */
export function pendingMemberIds(...pending: readonly (readonly { readonly userId: string }[])[]): readonly string[] {
  return pending.flatMap((vars) => vars.map((v) => v.userId));
}

/** A member as the list renders it. */
export interface MemberRow extends Member {
  /** The role its row shows: the one an in-flight change gives, else the one held. */
  readonly shownRole: string;
}

/** The list's rows, each in-flight role change applied over what the row shows (`bzh:frontend-pending-override`).
 * `role` stays the held one, which decides the row's controls. */
export function memberRows(
  members: readonly Member[],
  pending: readonly { readonly userId: string; readonly role: MemberRole }[],
  changes: readonly GrantChange[] = [],
  roles: readonly Choice[] = [],
  areas: readonly Choice[] = [],
): readonly MemberRow[] {
  const given = new Map(pending.map((vars) => [vars.userId, vars.role]));
  return members.map(member => {
    const change = changes.find(c => c.userId === member.userId || c.userId === member.username);
    const row = { ...member, shownRole: given.get(member.userId) ?? openWord(member.role) };
    if (!change) return row;
    const grants = member.grants.filter(g => g.area !== change.area);
    const held = member.grants.find(g => g.area === change.area);
    const role = roles.find(r => r.value === change.roleId);
    if (role) grants.push({
      area: change.area, areaName: held?.areaName ?? areas.find(a => a.value === change.area)?.label ?? change.area,
      roleId: role.value, roleName: role.label, assignableRoleIds: held?.assignableRoleIds ?? [], revocable: held?.revocable ?? false,
    });
    return { ...row, grants };
  });
}

/** The roles a member's selector offers: the roles the hub lets the actor give them, in the hub's order, with the role
 * they hold first when the hub does not list it. */
export function roleChoices(member: Member): readonly MemberRole[] {
  const assignable = member.assignableRoles;
  return typeof member.role !== 'string' || assignable.includes(member.role) ? assignable : [member.role, ...assignable];
}

/** What the revocation dialog asks before ending `member`'s membership; `null` with no member. */
export function revokePrompt(member: Member | null) {
  if (member === null) return null;
  return {
    heading: 'Revoke membership',
    message: `${member.displayName} (${member.username}) loses access to this tenant. An invitation brings them back.`,
    confirmLabel: 'Revoke',
    variant: 'danger' as const,
  };
}

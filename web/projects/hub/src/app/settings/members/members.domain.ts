import type { Open } from 'fleet/core';

/** Roles this build understands; only these can be assigned. */
export type MemberRole = 'pending' | 'guest' | 'contributor' | 'admin' | 'superuser';
export type HeldMemberRole = Open<MemberRole>;

export interface MemberGrant {
  readonly area: string;
  readonly areaName: string;
  readonly roleId: string;
  readonly roleName: string;
  readonly assignableRoleIds: readonly string[];
  readonly revocable: boolean;
}

export interface GrantChange {
  readonly userId: string;
  readonly area: string;
  readonly roleId: string | null;
}

export interface MemberWork {
  readonly chunks: number;
  readonly cadences: number;
  readonly sentinels: number;
}

export interface PendingInvitation {
  readonly id: string;
  readonly email: string;
  readonly area: string;
  readonly roleId: string | null;
  readonly roleName: string;
}

export type InvitationChange =
  | { readonly kind: 'create'; readonly email: string; readonly area: string; readonly roleId: string }
  | { readonly kind: 'edit'; readonly id: string; readonly roleId: string };

export interface Member {
  readonly userId: string;
  readonly username: string;
  readonly displayName: string;
  readonly email: string | null;
  readonly role: HeldMemberRole;
  readonly hubAdmin: boolean;
  readonly createdAt: string;
  readonly identities: readonly { readonly providerName: string; readonly handle: string }[];
  readonly assignableRoles: readonly MemberRole[];
  readonly grants: readonly MemberGrant[];
  readonly removable: boolean;
  readonly canHandTo: boolean;
  readonly revocable: boolean;
}

/** Whether this is the signed-in actor's own membership. */
export function isOwnMember(member: Member, currentUserId: string | null): boolean {
  return member.userId === currentUserId;
}

/** The hub's offered roles govern changes, except that the actor's own membership is read-only. */
export function canChangeRole(member: Member, currentUserId: string | null): boolean {
  return !isOwnMember(member, currentUserId) && member.assignableRoles.some((role) => role !== member.role);
}

/** Revocation requires the hub's permission and cannot target the actor's own membership. */
export function canRevoke(member: Member, currentUserId: string | null): boolean {
  return !isOwnMember(member, currentUserId) && member.revocable;
}

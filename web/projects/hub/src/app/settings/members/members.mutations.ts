import { inject } from '@angular/core';
import { QueryClient, injectMutation } from '@tanstack/angular-query-experimental';

import {
  grantAreaApiMembersUserIdGrantsAreaPut, grantMembershipApiMembersUserIdPut, hubApi,
  revokeAreaApiMembersUserIdGrantsAreaDelete, revokeMembershipApiMembersUserIdDelete,
} from 'fleet/hub-api';
import { type GrantChange, type InvitationChange, type Member, type MemberRole } from './members.domain';
import { fromMemberView, toGrantRequest, toInvitationRequest, toMemberRoleRequest } from './members.translate';
import { memberGrantMutationKey, memberInvitationMutationKey, memberRoleMutationKey, revokeMemberMutationKey } from '../../core/mutation-keys';
import { hubMembersKey, memberInvitationsKey, hubRolesKey } from '../../core/query-keys';

/** A role change's variables: the member and the membership role they are given. */
export interface MemberRoleVars {
  readonly userId: string;
  readonly role: MemberRole;
}

/** A revocation's variables: the member whose membership ends. */
export interface RevokeMemberVars {
  readonly userId: string;
  readonly handTo?: string;
}

function refreshHolders(client: QueryClient, queryKey: readonly string[]) {
  return Promise.all([queryKey, hubRolesKey].map(key => client.invalidateQueries({ queryKey: key })));
}

export function injectMemberGrantMutation() {
  const queryClient = inject(QueryClient);
  return injectMutation(() => ({
    mutationKey: memberGrantMutationKey,
    mutationFn: async ({ userId, area, roleId }: GrantChange) => {
      const path = { user_id: userId, area };
      const { error } = roleId === null
        ? await revokeAreaApiMembersUserIdGrantsAreaDelete({ path, throwOnError: false })
        : await grantAreaApiMembersUserIdGrantsAreaPut({ path, body: toGrantRequest(roleId), throwOnError: false });
      if (error) throw error;
    },
    onSettled: () => refreshHolders(queryClient, hubMembersKey),
  }));
}

export function injectMemberInvitationMutation() {
  const queryClient = inject(QueryClient);
  return injectMutation(() => ({
    mutationKey: memberInvitationMutationKey,
    gcTime: 0,
    mutationFn: async (change: InvitationChange) => {
      if (change.kind === 'create') {
        const { data, error } = await hubApi.createInvitationApiInvitationsPost({
          body: toInvitationRequest(change), throwOnError: false,
        });
        if (error) throw error;
        return data.token;
      }
      const { error } = await hubApi.editInvitationApiInvitationsInvitationIdPatch({
        path: { invitation_id: change.id }, body: toGrantRequest(change.roleId), throwOnError: false,
      });
      if (error) throw error;
      return null;
    },
    onSettled: () => refreshHolders(queryClient, memberInvitationsKey),
  }));
}

/**
 * `PUT /api/members/{user_id}` — give a member of the board's tenant another membership role. Every rule (your own
 * role, the tenant's last admin, a role no membership holds) is the hub's; a refusal rejects, and is the caller's error
 * state rather than re-derived here. Settling re-reads the listing, so each row's offered changes follow the new roles.
 */
export function injectMemberRoleMutation() {
  const queryClient = inject(QueryClient);
  return injectMutation(() => ({
    mutationKey: memberRoleMutationKey,
    mutationFn: async (vars: MemberRoleVars): Promise<Member> => {
      const { data, error } = await grantMembershipApiMembersUserIdPut({
        path: { user_id: vars.userId },
        body: toMemberRoleRequest(vars.role),
        throwOnError: false,
      });
      if (error) throw error;
      return fromMemberView(data!);
    },
    onSettled: () => refreshHolders(queryClient, hubMembersKey),
  }));
}

/**
 * `DELETE /api/members/{user_id}` — end a member's membership in the board's tenant. The hub refuses your own and the
 * tenant's last admin; a refusal rejects, as {@link injectMemberRoleMutation}'s does. Settling re-reads the listing.
 */
export function injectRevokeMemberMutation() {
  const queryClient = inject(QueryClient);
  return injectMutation(() => ({
    mutationKey: revokeMemberMutationKey,
    mutationFn: async (vars: RevokeMemberVars): Promise<void> => {
      const { error } = await revokeMembershipApiMembersUserIdDelete({
        path: { user_id: vars.userId },
        query: vars.handTo ? { hand_to: vars.handTo } : undefined,
        throwOnError: false,
      });
      if (error) throw error;
    },
    onSettled: () => refreshHolders(queryClient, hubMembersKey),
  }));
}

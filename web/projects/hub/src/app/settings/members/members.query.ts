import { injectQuery } from '@tanstack/angular-query-experimental';

import { hubApi, type MemberView, listMembersApiMembersGet, memberWorkApiMembersUserIdWorkGet } from 'fleet/hub-api';
import { fromMemberView, pendingInvitations } from './members.translate';
import { hubMembersKey, memberInvitationsKey, memberWorkKey } from '../../core/query-keys';
import type { MemberWork } from './members.domain';

/**
 * `GET /api/members` — members and grants within the actor's management reach. A `403` renders as this query's error
 * state. No SSE event names a membership change, so it carries no live-invalidation wiring; the membership mutations
 * invalidate it directly. `enabled` holds the read back while it is false — a caller that only names members, for an
 * actor who may lack `user:manage`.
 */
export function injectMembersQuery(enabled: () => boolean = () => true) {
  return injectQuery(() => ({
    queryKey: hubMembersKey,
    enabled: enabled(),
    select: (rows: MemberView[]) => rows.map(fromMemberView),
    queryFn: async (): Promise<MemberView[]> => {
      const { data, error } = await listMembersApiMembersGet({ throwOnError: false });
      if (error) throw error;
      return data ?? [];
    },
  }));
}

export function injectMemberInvitationsQuery(enabled: () => boolean) {
  return injectQuery(() => ({
    queryKey: memberInvitationsKey,
    enabled: enabled(),
    queryFn: async () => {
      const { data, error } = await hubApi.listInvitationsApiInvitationsGet({ throwOnError: false });
      if (error) throw error;
      return pendingInvitations(data);
    },
  }));
}

export function injectMemberWorkQuery(target: () => string | null) {
  return injectQuery(() => {
    const userId = target();
    return {
      queryKey: memberWorkKey(userId),
      enabled: userId !== null,
      gcTime: 0,
      queryFn: async (): Promise<MemberWork> => {
        const { data, error } = await memberWorkApiMembersUserIdWorkGet({
          path: { user_id: userId! }, throwOnError: false,
        });
        if (error) throw error;
        return { chunks: data.chunks, cadences: data.cadences, sentinels: data.sentinels };
      },
    };
  });
}

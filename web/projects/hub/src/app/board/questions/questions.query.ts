import { inject } from '@angular/core';
import { injectQuery } from '@tanstack/angular-query-experimental';

import { type QuestionView, listOpenQuestionsApiQuestionsGet, LIVE_COVERED_POLL_BACKSTOP_MS } from 'fleet/shell';
import { VIEWER_SCOPE } from '../../core/auth/me.query';
import { hubQuestionsKey, lensedKey } from '../../core/query-keys';
import { injectProjectFilter } from '../../core/project-filter';
import { fromBoardQuestion } from './questions.translate';

/**
 * Hub `GET /api/questions` read — every open (unanswered) question across the
 * fleet, through TanStack Query and the generated hub
 * client (bzh:generated-client). This is the fleet-wide ask list, distinct from a
 * single chunk's `questions` in its detail aggregate.
 *
 * Under a project lens the read carries `?project=`, so the hub narrows the list to the lensed project's questions
 * whatever the board's chunk list holds. The key carries both the lens and viewer reach.
 *
 * Freshness: `EVENT_INVALIDATION_REGISTRY` (`web/projects/hub/src/app/core/live/hub-live-updates.ts`).
 */
function questionsQueryOptions(project: string | null, scope: string | null) {
  return {
      queryKey: [...lensedKey(hubQuestionsKey, project), scope],
      enabled: scope !== null,
      queryFn: async ({ signal }: { signal: AbortSignal }): Promise<QuestionView[]> => {
        const { data, error } = await listOpenQuestionsApiQuestionsGet({
          query: { project: project ?? undefined },
          signal,
          throwOnError: false,
        });
        if (error) throw error;
        return data ?? [];
      },
      refetchInterval: LIVE_COVERED_POLL_BACKSTOP_MS,
  };
}

export function injectBoardQuestionsQuery() {
  const scope = inject(VIEWER_SCOPE);
  const projectFilter = injectProjectFilter();
  return injectQuery(() => ({
    ...questionsQueryOptions(projectFilter(), scope()),
    select: (questions: QuestionView[]) => questions.map(fromBoardQuestion),
  }));
}

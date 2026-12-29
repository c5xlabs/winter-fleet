import {
  DestroyRef,
  ENVIRONMENT_INITIALIZER,
  type EnvironmentProviders,
  inject,
  makeEnvironmentProviders,
} from '@angular/core';
import { Router } from '@angular/router';

import { QueryClient } from '@tanstack/angular-query-experimental';
import { hubMeKey } from '../query-keys';
import { hubClient, problemType } from 'fleet/shell';
import { redirectToLogin } from './auth-redirect';

/**
 * The 401 interceptor: registers a response interceptor on the hub client. A missing verb
 * refreshes the active session. A `401`
 * routes the app to `/login`, stashing the current route for a post-login return
 * (`redirectToLogin`).
 */
export function provideAuthInterceptor(): EnvironmentProviders {
  return makeEnvironmentProviders([
    {
      provide: ENVIRONMENT_INITIALIZER,
      multi: true,
      useFactory: () => {
        const router = inject(Router);
        const queries = inject(QueryClient);
        const destroy = inject(DestroyRef);
        return () => {
          const registration = hubClient.interceptors.response.use(async (response) => {
            if (response.status === 401) {
              redirectToLogin(router);
            } else if (response.status === 403) {
              const problem: unknown = await response.clone().json().catch(() => null);
              const type = problemType(problem);
              if (type === 'urn:blizzard:problem:permission-required' || type === 'urn:blizzard:problem:cadence-admission-refused') {
                void queries.invalidateQueries({ queryKey: hubMeKey });
              }
            }
            return response;
          });
          destroy.onDestroy(() => hubClient.interceptors.response.eject(registration));
        };
      },
    },
  ]);
}

import { inject } from '@angular/core';
import { type CanActivateFn, Router } from '@angular/router';
import { QueryClient } from '@tanstack/angular-query-experimental';

import { can, readMe } from './me.query';
import { inSelectedTenant } from './session.domain';
import { fromMeResponse } from './session.translate';
import { TenantContext } from './tenant-context';
import { lensSegmentOf, lensedUrl } from '../project-lens';
import { hubMeKey } from '../query-keys';

/** Direct links to runner and tenant configuration pages need the same view as their navigation entries. */
export const tenantViewGuard: CanActivateFn = async (_route, state) => {
  const tenant = inject(TenantContext);
  const router = inject(Router);
  const me = await inject(QueryClient).ensureQueryData({ queryKey: hubMeKey, queryFn: readMe, retry: false });
  if (me) {
    const session = fromMeResponse(me);
    if (can(inSelectedTenant(session, tenant.resolve(session.tenants)), 'fleet:view')) return true;
  }
  return router.parseUrl(lensedUrl('/board', lensSegmentOf(state.url)));
};

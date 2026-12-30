import { inject } from '@angular/core';
import { type CanActivateFn, Router } from '@angular/router';
import { QueryClient } from '@tanstack/angular-query-experimental';

import { canAnywhere, readMe } from '../core/auth/me.query';
import { can, inSelectedTenant } from '../core/auth/session.domain';
import { fromMeResponse } from '../core/auth/session.translate';
import { TenantContext } from '../core/auth/tenant-context';
import { lensSegmentOf, lensedUrl } from '../core/project-lens';
import { hubMeKey } from '../core/query-keys';

/** A project manager can inspect roles and manage identities even without a tenant-wide grant. */
export const managerGuard = requireManager(canAnywhere);
export const tenantManagerGuard = requireManager(can);

function requireManager(check: typeof canAnywhere): CanActivateFn {
  return async (_route, state) => {
    const tenant = inject(TenantContext);
    const router = inject(Router);
    const me = await inject(QueryClient).ensureQueryData({ queryKey: hubMeKey, queryFn: readMe, retry: false });
    if (me) {
      const session = fromMeResponse(me);
      if (check(inSelectedTenant(session, tenant.resolve(session.tenants)), 'user:manage')) return true;
    }
    return router.parseUrl(lensedUrl('/settings/account', lensSegmentOf(state.url)));
  };
}

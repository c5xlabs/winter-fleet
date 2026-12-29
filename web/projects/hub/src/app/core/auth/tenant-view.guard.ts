import { inject } from '@angular/core';
import { type ActivatedRouteSnapshot, type CanActivateFn, Router } from '@angular/router';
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
  return router.parseUrl(tenantViewFallback(state.url));
};

export function tenantViewFallback(url: string): string {
  return lensedUrl('/board', lensSegmentOf(url));
}

/** The guard can live above the active detail (including a Fleet host or runner). */
function requiresTenantView(route: ActivatedRouteSnapshot): boolean {
  return !!route.routeConfig?.canActivate?.includes(tenantViewGuard) || route.children.some(requiresTenantView);
}

export function revokedTenantRedirect(ready: boolean, tenantWide: boolean, url: string, route: ActivatedRouteSnapshot): string | null {
  return ready && !tenantWide && requiresTenantView(route) ? tenantViewFallback(url) : null;
}

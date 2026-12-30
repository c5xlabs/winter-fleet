import type { Signal } from '@angular/core';
import { injectQuery } from '@tanstack/angular-query-experimental';
import { keyChoicesApiKeysChoicesGet, listKeysApiKeysGet, tenantKeysApiTenantKeysGet } from 'fleet/hub-api';
import { TENANT_HEADER } from '../../core/auth/tenant-context';
import { accessKeyChoicesKey, accessKeyListKey } from '../../core/query-keys';
import { fromChoices, fromKey } from './keys.translate';

export function injectKeysQuery(tenant: Signal<boolean>) {
  return injectQuery(() => {
    const list = tenant() ? tenantKeysApiTenantKeysGet : listKeysApiKeysGet;
    return {
      queryKey: accessKeyListKey(tenant()),
      queryFn: async () => {
        const { data, error } = await list({ throwOnError: false });
        if (error) throw error;
        return data.map(fromKey);
      },
      retry: false,
    };
  });
}

export function injectKeyChoicesQuery(enabled: Signal<boolean>, selectedTenant?: Signal<string>) {
  return injectQuery(() => {
    const tenant = selectedTenant?.();
    return {
      queryKey: accessKeyChoicesKey(tenant),
      enabled: enabled(),
      queryFn: async () => {
        const { data, error } = await keyChoicesApiKeysChoicesGet({
          throwOnError: false, headers: tenant ? { [TENANT_HEADER]: tenant } : {},
        });
        if (error) throw error;
        return fromChoices(data);
      },
    };
  });
}

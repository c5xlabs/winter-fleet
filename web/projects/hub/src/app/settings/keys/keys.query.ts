import type { Signal } from '@angular/core';
import { injectQuery } from '@tanstack/angular-query-experimental';
import { keyChoicesApiKeysChoicesGet, listKeysApiKeysGet, tenantKeysApiTenantKeysGet } from 'fleet/hub-api';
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

export function injectKeyChoicesQuery(enabled: Signal<boolean>) {
  return injectQuery(() => ({
    queryKey: accessKeyChoicesKey,
    enabled: enabled(),
    queryFn: async () => {
      const { data, error } = await keyChoicesApiKeysChoicesGet({ throwOnError: false });
      if (error) throw error;
      return fromChoices(data);
    },
  }));
}

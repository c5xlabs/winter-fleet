import { injectMutation } from '@tanstack/angular-query-experimental';
import {
  approveDeviceApiAuthDeviceRequestsRequestIdApprovalPost,
  denyDeviceApiAuthDeviceRequestsRequestIdDenialPost,
  lookupDeviceApiAuthDeviceLookupsPost,
} from 'fleet/hub-api';
import { decideDeviceKey, lookupDeviceKey } from '../core/mutation-keys';
import type { NewKey } from '../settings/keys/keys.domain';
import { keyBody } from '../settings/keys/keys.translate';

export function injectDeviceLookup() {
  return injectMutation(() => ({
    mutationKey: lookupDeviceKey,
    gcTime: 0,
    mutationFn: async (code: string) => {
      const { data, error } = await lookupDeviceApiAuthDeviceLookupsPost({ body: { user_code: code }, throwOnError: false });
      if (error) throw error;
      return {
        id: data.request_id, machine: data.machine_name, address: data.address,
        asked: data.asked_at, expires: data.expires_at,
      };
    },
  }));
}

type Decision = 'deny' | 'session' | { tenant: string; key: NewKey };

export function injectDeviceDecision() {
  return injectMutation(() => ({
    mutationKey: decideDeviceKey,
    gcTime: 0,
    mutationFn: async ({ id, decision }: { id: string; decision: Decision }) => {
      const path = { request_id: id };
      if (decision === 'deny') {
        const { error } = await denyDeviceApiAuthDeviceRequestsRequestIdDenialPost({ path, throwOnError: false });
        if (error) throw error;
        return 'Request denied.';
      }
      const { error } = await approveDeviceApiAuthDeviceRequestsRequestIdApprovalPost({
        path, throwOnError: false,
        body: { grant: decision === 'session' ? { kind: 'session' } : {
          kind: 'key', tenant_id: decision.tenant, key: keyBody(decision.key),
        } },
      });
      if (error) throw error;
      return 'Approved. Return to the machine to finish.';
    },
  }));
}

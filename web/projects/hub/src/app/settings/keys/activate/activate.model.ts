import { errorMessage } from 'fleet/core';
import type { Membership } from '../../../core/auth/session.domain';

export function tenantOptions(memberships: readonly Membership[]) {
  return memberships.map(t => ({ value: t.tenant_id, label: t.name }));
}

export function activationError(error: unknown): string | null {
  return error ? errorMessage(error, 'Could not complete the request.') : null;
}

import { errorMessage } from 'fleet/core';
import type { Membership } from '../../../core/auth/session.domain';

export function tenantOptions(memberships: readonly Membership[]) {
  return memberships.map(t => ({ value: t.tenant_id, label: t.name }));
}

export function keyTenantId(memberships: readonly Membership[], current: Membership | null, previous?: string): string {
  const selected = memberships.find(t => t.tenant_id === previous);
  return selected?.tenant_id ?? current?.tenant_id ?? memberships[0]?.tenant_id ?? '';
}

export function tenantName(memberships: readonly Membership[], id: string): string {
  return memberships.find(t => t.tenant_id === id)?.name ?? '';
}

export function activationError(error: unknown): string | null {
  return error ? errorMessage(error, 'Could not complete the request.') : null;
}

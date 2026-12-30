import type { Open } from 'fleet/core';

export interface KeyGrant {
  kind: 'person';
  roleId: string;
  role: string;
  area: string;
  projectId: string | null;
}

export interface KeyIdentity {
  kind: 'identity';
  identityId: string;
  name: string;
}

export interface KeyChoices {
  grants: KeyGrant[];
  identities: KeyIdentity[];
  defaultDays: number;
  longestDays: number;
}

export interface KeyView {
  id: string;
  name: string;
  hint: string;
  person: string;
  actsAs: KeyGrant | KeyIdentity;
  createdAt: string;
  expiresAt: string;
  lastUsedAt: string | null;
  state: Open<'live' | 'expiring-soon' | 'expired' | 'ended' | 'revoking'>;
}

export interface NewKey {
  name: string;
  actsAs: KeyGrant | KeyIdentity;
  expiresInDays: number;
  replaces: string | null;
}

export function keyChoiceId(choice: KeyGrant | KeyIdentity): string {
  return choice.kind === 'identity' ? `identity:${choice.identityId}`
    : JSON.stringify([choice.roleId, choice.projectId]);
}

export function keyChoiceLabel(choice: KeyGrant | KeyIdentity): string {
  return choice.kind === 'identity' ? `Identity: ${choice.name}` : `${choice.role} · ${choice.area}`;
}

export function keyStatus(state: KeyView['state']) {
  switch (state) {
    case 'revoking': return { label: 'Revoking…', active: false, tone: 'waiting' } as const;
    case 'live': return { label: 'Live', active: true, tone: 'running' } as const;
    case 'expiring-soon': return { label: 'Expiring soon', active: true, tone: 'waiting' } as const;
    case 'expired': return { label: 'Expired', active: false, tone: 'stale' } as const;
    case 'ended': return { label: 'Ended', active: false, tone: 'idle' } as const;
    default: return { label: state.raw, active: false, tone: 'idle' } as const;
  }
}

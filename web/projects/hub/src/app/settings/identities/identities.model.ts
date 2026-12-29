import type { IdentityChange, IdentityDraft } from './identities.domain';

/** Creation has its own slot, independent of every existing identity. */
export function identityKey(change: IdentityChange): string | null {
  return 'remove' in change ? change.remove : change.id;
}

export function pendingIds(changes: readonly IdentityChange[]) {
  return new Set(changes.map(identityKey));
}

export function withoutDraft(drafts: readonly IdentityDraft[], id: string | null) {
  return drafts.filter(draft => draft.id !== id);
}

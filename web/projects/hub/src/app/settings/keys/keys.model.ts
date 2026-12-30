import { errorMessage, isPendingFor } from 'fleet/core';
import type { KeyView } from './keys.domain';

export function withRevocations(keys: readonly KeyView[], pending: readonly string[]): KeyView[] {
  return keys.map(key => isPendingFor(pending, id => id === key.id) ? { ...key, state: 'revoking' } : key);
}

export function issueError(error: unknown): string | null {
  return error == null ? null : errorMessage(error, 'Could not create the access key.');
}

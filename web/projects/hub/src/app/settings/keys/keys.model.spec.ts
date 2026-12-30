import type { KeyView } from './keys.domain';
import { issueError, withRevocations } from './keys.model';

describe('Key management', () => {
  it('predicts only the selected revocation and restores the list on refusal', () => {
    const key: KeyView = {
      id: 'one', name: 'Build', hint: '1234', person: 'Sam', state: 'live',
      actsAs: { kind: 'identity', identityId: 'bot', name: 'Builder' },
      createdAt: '2026-01-01', expiresAt: '2026-02-01', lastUsedAt: null,
    };
    const rows = [key, { ...key, id: 'two' }];
    expect(withRevocations(rows, ['two']).map(row => row.state)).toEqual(['live', 'revoking']);
    expect(withRevocations([{ ...key, state: 'ended' }], [])[0].state).toBe('ended');
    expect(withRevocations(rows, []).map(row => row.state)).toEqual(['live', 'live']);
  });

  it('surfaces the hub’s reason for refusing issuance', () => {
    expect(issueError(null)).toBeNull();
    expect(issueError({ detail: 'Name already in use.' })).toBe('Name already in use.');
  });
});

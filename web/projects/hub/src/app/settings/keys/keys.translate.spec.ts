import { fromChoices, fromKey, keyBody } from './keys.translate';

describe('Key translation', () => {
  const role = { role_id: 'reader', name: 'Reader' };
  const area = { kind: 'project' as const, project_id: 'winter', name: 'Winter' };
  const actor = { kind: 'identity' as const, identity_id: 'bot', name: 'Builder', role, area };

  it('preserves the granted project and replacement id without widening malformed choices', () => {
    const choices = fromChoices({
      roles: [{ role, areas: [area, { kind: 'project' }] }], identities: [actor], default_days: 7, longest_days: 20,
    });
    expect(choices.grants).toHaveLength(1);
    const draft = { name: 'Build', expiresInDays: choices.defaultDays, replaces: 'previous' };
    expect(keyBody({ ...draft, actsAs: choices.grants[0] })).toEqual({
      name: 'Build', expires_in_days: 7, replaces: 'previous',
      acts_as: { kind: 'person', role_id: 'reader', area: { kind: 'project', project_id: 'winter' } },
    });
    expect(keyBody({ ...draft, actsAs: choices.identities[0] }).acts_as).toEqual({ kind: 'identity', identity_id: 'bot' });
  });

  it('keeps the person distinct from the identity and takes the warning from the hub', () => {
    expect(fromKey({
      key_id: 'key', name: 'Build', hint: '1234', person: { user_id: 'sam', name: 'Sam' }, acts_as: actor,
      created_at: '2026-01-01', expires_at: '2026-01-11', last_used_at: null, state: 'expiring-soon',
    })).toMatchObject({ person: 'Sam', actsAs: { name: 'Builder' }, state: 'expiring-soon' });
  });
});

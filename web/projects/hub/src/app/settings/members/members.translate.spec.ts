import { describe, expect, it } from 'vitest';
import type { MemberView } from 'fleet/hub-api';
import { canChangeRole } from './members.domain';
import { member } from './members.builders';
import { memberWire } from './members-fixture.translate';
import { fromMemberView, toMemberRoleRequest } from './members.translate';
import { handoverChoices, roleChoices } from './members-page.model';

describe('member boundary', () => {
  it('translates every served field independently', () => {
    const wire: MemberView = {
      user_id: 'usr_wire', username: 'lin', display_name: 'Lin Example', email: 'lin@example.test',
      role: 'contributor', hub_admin: true, created_at: '2026-11-19T09:12:34Z',
      identities: [{ provider_name: 'github', handle: 'lin-gh' }, { provider_name: 'gitlab', handle: 'lin-gl' }],
      assignable_roles: ['admin', 'guest'], revocable: true,
      grants: [], removable: true, can_hand_to: true,
    };
    expect(fromMemberView(wire)).toEqual({
      userId: 'usr_wire', username: 'lin', displayName: 'Lin Example', email: 'lin@example.test',
      role: 'contributor', hubAdmin: true, createdAt: '2026-11-19T09:12:34Z',
      identities: [{ providerName: 'github', handle: 'lin-gh' }, { providerName: 'gitlab', handle: 'lin-gl' }],
      assignableRoles: ['admin', 'guest'], revocable: true,
      grants: [], removable: true, canHandTo: true,
    });
  });

  it('offers only hub-approved takers distinct from the departing member', () => {
    const manager = member({ userId: 'manager', username: 'lin', role: 'pending', canHandTo: true });
    const admin = member({ userId: 'admin', role: 'admin', canHandTo: false });
    const departing = member({ userId: 'departing', role: 'admin', canHandTo: true });
    expect(handoverChoices([manager, admin, departing], departing)).toEqual([
      { value: '', label: 'Leave it waiting' },
      { value: 'manager', label: 'lin' },
    ]);
  });

  it('preserves an unlisted held role and excludes unlisted assignable roles', () => {
    const wire = memberWire(member({ role: { kind: 'unknown', raw: 'future' }, assignableRoles: ['guest', 'admin'] }));
    wire.assignable_roles = [wire.role, ...wire.assignable_roles];
    const result = fromMemberView(wire);
    expect(result.role).toEqual({ kind: 'unknown', raw: 'future' });
    expect(result.assignableRoles).toEqual(['guest', 'admin']);
    expect(roleChoices(result)).toEqual(['guest', 'admin']);
    expect(canChangeRole(result, 'another')).toBe(true);
    expect(canChangeRole(result, result.userId)).toBe(false);
  });

  it('encodes known roles for requests', () => {
    expect(toMemberRoleRequest('contributor')).toEqual({ role: 'contributor' });
  });
});

import { navAccess } from './nav-access.model';
import { session } from './session.builders';

describe('navAccess', () => {
  it('grants nothing without a session', () => {
    expect(navAccess(null, true)).toEqual({ setup: false, hubSettings: false, members: false, projectAccess: false, keys: false });
    expect(navAccess(undefined, true)).toEqual({ setup: false, hubSettings: false, members: false, projectAccess: false, keys: false });
  });

  it('opens Setup to a viewer', () => {
    expect(navAccess(session(), true)).toEqual({ setup: true, hubSettings: false, members: false, projectAccess: false, keys: false });
  });

  it('opens Setup and Members for project grants without exposing hub settings', () => {
    const me = session({ permissions: [], reach: { tenant: [], projects: { winter: ['fleet:view', 'user:manage'] } } });
    expect(navAccess(me, true)).toEqual({ setup: true, hubSettings: false, members: true, projectAccess: false, keys: false });
    expect(navAccess(me, false)).toEqual({ setup: true, hubSettings: false, members: false, projectAccess: false, keys: false });
  });

  it('opens Members and Setup to a user manager once a login is configured', () => {
    const me = session({ permissions: ['fleet:view', 'user:manage'] });
    expect(navAccess(me, true)).toEqual({ setup: true, hubSettings: false, members: true, projectAccess: false, keys: false });
    expect(navAccess(me, false)).toEqual({ setup: true, hubSettings: false, members: false, projectAccess: false, keys: false });
  });

  it('opens Hub settings and Setup to a settings admin whether or not a login is configured', () => {
    const me = session({ permissions: ['fleet:view', 'settings:admin'] });
    expect(navAccess(me, true)).toEqual({ setup: true, hubSettings: true, members: false, projectAccess: false, keys: false });
    expect(navAccess(me, false)).toEqual({ setup: true, hubSettings: true, members: false, projectAccess: false, keys: false });
  });

  it('opens all three to a caller holding both permissions', () => {
    const me = session({ permissions: ['user:manage', 'settings:admin'] });
    expect(navAccess(me, true)).toEqual({ setup: true, hubSettings: true, members: true, projectAccess: false, keys: false });
  });
});

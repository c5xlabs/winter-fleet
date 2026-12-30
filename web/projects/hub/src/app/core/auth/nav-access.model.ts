import { type Session, can, canAnywhere } from './session.domain';

/** Which of the hub's configuration surfaces the caller may reach. */
export interface NavAccess {
  /** The Setup group: visible with project reach or administrative access. */
  readonly setup: boolean;
  /** Settings → Hub settings: needs `settings:admin`. */
  readonly hubSettings: boolean;
  /** Settings → Members: needs `user:manage` and a login provider or project access. */
  readonly members: boolean;
  readonly projectAccess?: boolean;
  readonly keys?: boolean;
}

/** Tenant configuration has no project-scoped view. */
export function visibleSetupSection(key: string, tenantWide: boolean): boolean {
  return tenantWide || !['forges', 'credentials', 'secrets'].includes(key);
}

/** The one access rule the sidebar and the Settings tab row both gate on. `authEnabled` is whether the hub offers any
 * login provider. */
export function navAccess(session: Session | null | undefined, authEnabled: boolean, projectAccess = false, accessKeys = false): NavAccess {
  const manager = canAnywhere(session, 'user:manage');
  const members = manager && (authEnabled || projectAccess);
  const hubSettings = can(session, 'settings:admin');
  return {
    setup: canAnywhere(session, 'fleet:view') || members || hubSettings,
    hubSettings, members, projectAccess: projectAccess && manager,
    keys: accessKeys && can(session, 'user:manage'),
  };
}

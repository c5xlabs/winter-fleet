import { type Session, can, canAnywhere } from './session.domain';

/** Which of the hub's configuration surfaces the caller may reach. */
export interface NavAccess {
  /** The Setup group: visible with project reach or administrative access. */
  readonly setup: boolean;
  /** Settings → Hub settings: needs `settings:admin`. */
  readonly hubSettings: boolean;
  /** Settings → Members: needs `user:manage` and a configured login — under `auth.mode = "none"` there are no members
   * to manage. */
  readonly members: boolean;
}

/** Tenant configuration has no project-scoped view. */
export function visibleSetupSection(key: string, tenantWide: boolean): boolean {
  return tenantWide || !['forges', 'credentials', 'secrets'].includes(key);
}

/** The one access rule the sidebar and the Settings tab row both gate on. `authEnabled` is whether the hub offers any
 * login provider. */
export function navAccess(session: Session | null | undefined, authEnabled: boolean): NavAccess {
  const members = canAnywhere(session, 'user:manage') && authEnabled;
  const hubSettings = can(session, 'settings:admin');
  return { setup: canAnywhere(session, 'fleet:view') || members || hubSettings, hubSettings, members };
}

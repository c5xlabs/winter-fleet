/** One permission a session can carry — the permissions this build can name. */
export type Permission =
  | 'fleet:view'
  | 'chunk:ingest'
  | 'chunk:control'
  | 'question:answer'
  | 'gate:resolve'
  | 'queue:reorder'
  | 'garden:triage'
  | 'routine:edit'
  | 'cadence:edit'
  | 'link:edit'
  | 'project:edit'
  | 'runner:pause'
  | 'runner:retire'
  | 'runner:add'
  | 'graph:edit'
  | 'user:manage'
  | 'transcript:read'
  | 'analytics:admin'
  | 'config:edit'
  | 'sentinel:edit'
  | 'tenant:admin'
  | 'membership:grant-any'
  | 'hub-admin:grant'
  | 'export:admin'
  | 'settings:admin';

/** One tenant the signed-in person holds a membership in, with that membership's permissions. */
export interface Membership {
  readonly tenant_id: string;
  readonly name: string;
  readonly permissions: readonly Permission[];
}

/** The signed-in person as the board reads them. `permissions` are the ones held in the tenant the hub resolved for
 * the read; `tenant_resolved` is false when the read named no tenant the hub could settle, so the permissions name
 * none yet. */
export interface Session {
  readonly user_id: string;
  readonly username: string;
  readonly display_name: string;
  readonly permissions: readonly Permission[];
  readonly tenants: readonly Membership[];
  readonly reach: {
    readonly tenant: readonly Permission[];
    readonly projects: Readonly<Record<string, readonly Permission[]>>;
  };
  readonly tenant_resolved: boolean;
  /** The address the hub gives for itself, `null` when its configuration names none. */
  readonly public_url: string | null;
}

/** Which tenant the board acts in, settled from the caller's memberships:
 * `none` — no membership, so nothing to enter; `choose` — several, and neither this tab's tenant nor the browser's
 * last choice is still one of them; `selected` — the membership the board acts in. */
export type TenantResolution =
  | { readonly kind: 'none' }
  | { readonly kind: 'choose'; readonly tenants: readonly Membership[] }
  | {
      readonly kind: 'selected';
      readonly tenant: Membership;
      readonly tenants: readonly Membership[];
    };

/** Settles the tenant from the caller's memberships: the only one when there is one; with several, `held` (the tab's
 * tenant) while it is still a membership, else `last` (the browser's last choice) while it is, else a choice. */
export function resolveTenant(
  tenants: readonly Membership[],
  held: string | null,
  last: string | null,
): TenantResolution {
  if (tenants.length === 0) return { kind: 'none' };
  if (tenants.length === 1)
    return { kind: 'selected', tenant: tenants[0], tenants };
  const kept =
    tenants.find((t) => t.tenant_id === held) ??
    tenants.find((t) => t.tenant_id === last);
  return kept === undefined
    ? { kind: 'choose', tenants }
    : { kind: 'selected', tenant: kept, tenants };
}

/** The session as the board reads it, in the selected tenant. The hub answers `permissions` for the tenant the request
 * named, and every call names the selected one, so a resolved answer is already that membership's and stands. A read
 * made before the tenant was settled — no header among several memberships, or one naming a tenant the caller has
 * left — resolves none; the selected membership's permissions stand in for it. */
export function inSelectedTenant(
  session: Session,
  resolution: TenantResolution,
): Session {
  if (resolution.kind !== 'selected' || session.tenant_resolved) return session;
  return {
    ...session,
    permissions: resolution.tenant.permissions,
    reach: { tenant: resolution.tenant.permissions, projects: {} },
    tenant_resolved: true,
  };
}

const hubVerbs = new Set<Permission>([
  'tenant:admin', 'membership:grant-any', 'hub-admin:grant', 'export:admin', 'settings:admin',
]);
const tenantOnly = new Set<Permission>([
  'graph:edit', 'config:edit', 'runner:add', 'runner:pause', 'runner:retire', 'analytics:admin',
]);

/** Without a project, only a tenant-wide grant counts. Hub verbs belong to the identity itself. */
export function can(
  session: Session | null | undefined,
  verb: Permission,
  projectId?: string | null,
): boolean {
  if (!session) return false;
  if (hubVerbs.has(verb)) return session.permissions.includes(verb);
  if (session.reach.tenant.includes(verb)) return true;
  return !!projectId && !tenantOnly.has(verb) && Object.hasOwn(session.reach.projects, projectId)
    && session.reach.projects[projectId].includes(verb);
}

/** List surfaces can open when even one project contributes the verb. */
export function canAnywhere(session: Session | null | undefined, verb: Permission): boolean {
  return can(session, verb) || (!!session && Object.keys(session.reach.projects).some(id => can(session, verb, id)));
}

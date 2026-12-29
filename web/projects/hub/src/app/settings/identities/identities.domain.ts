import { type Session, can } from '../../core/auth/session.domain';
import type { Project } from '../../core/project.domain';

export interface IdentityDraft {
  readonly id: string | null;
  readonly name: string;
  readonly roleId: string;
  readonly projectId: string;
}

export interface AutomationIdentity extends IdentityDraft {
  readonly id: string;
  readonly role: string;
  readonly area: string;
  readonly users: readonly string[];
  readonly assignable: readonly string[];
  readonly revocable: boolean;
}

export interface Choice {
  readonly value: string;
  readonly label: string;
}

export function managedAreas(session: Session | null | undefined, projects: readonly Project[]): Choice[] {
  const areas = projects.filter(p => can(session, 'user:manage', p.project_id))
    .map(p => ({ value: p.project_id, label: p.name }));
  if (can(session, 'user:manage')) areas.push({ value: '', label: 'Whole tenant' });
  return areas;
}

export function availableRoles(roles: readonly Choice[], original: AutomationIdentity | undefined, projectId: string) {
  if (!original || original.projectId !== projectId) return roles;
  return roles.filter(role => original.assignable.includes(role.value));
}

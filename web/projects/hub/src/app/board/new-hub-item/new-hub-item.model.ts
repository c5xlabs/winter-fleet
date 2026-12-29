import { type Urgency } from 'fleet/core';
import { can, canAnywhere, type Session } from '../../core/auth/session.domain';
import type { Project } from '../../core/project.domain';
import { urgencyOptions as buildUrgencyOptions } from '../../core/urgency-options.model';
import { activeDefaultUrgency } from '../../core/urgency-default.domain';

export function projectOptions(projects: readonly Project[]) {
  return projects.map((p) => ({ value: p.project_id, label: p.name }));
}
export function urgencyOptions(urgencies: readonly Urgency[]) {
  return buildUrgencyOptions(urgencies, { key: 'id', retired: 'exclude' });
}

/** The urgency a new item starts on: the active default, else none. */
export function defaultUrgencyId(urgencies: readonly Urgency[] | undefined): string | null {
  return activeDefaultUrgency(urgencies)?.id ?? null;
}

type Viewer = Session | null | undefined;

export function ingestProjects(viewer: Viewer, projects: readonly Project[]): readonly Project[] {
  return projects.filter((project) => can(viewer, 'chunk:ingest', project.project_id));
}

export function ingestAllowed(viewer: Viewer, slug: string | null, writable: readonly Project[]): boolean {
  return slug === null ? canAnywhere(viewer, 'chunk:ingest') : writable.some((p) => p.slug === slug);
}

/** Allow an empty selection through to the form's required-field validation. */
export function validIngestTarget(project: string, slug: string | null, writable: readonly Project[]): boolean {
  return slug !== null ? project === slug : !project || writable.some((p) => p.project_id === project);
}

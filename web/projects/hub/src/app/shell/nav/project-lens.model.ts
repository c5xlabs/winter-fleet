import { can, type Session } from '../../core/auth/session.domain';
import type { Project } from '../../core/project.domain';

/** One choice the project lens offers: All (`slug` null) or one project. */
export interface LensChoice {
  readonly slug: string | null;
  readonly label: string;
  /** The project's palette color; `null` for All. */
  readonly color: string | null;
}

/** A reach refresh can revoke projects before the cached list is replaced. */
export function lensChoices(projects: readonly Project[], viewer: Session | null | undefined): readonly LensChoice[] {
  return [
    { slug: null, label: 'All', color: null },
    ...projects.filter(project => can(viewer, 'fleet:view', project.project_id))
      .sort((a, b) => a.name.localeCompare(b.name))
      .map((project) => ({ slug: project.slug, label: project.name, color: project.color })),
  ];
}

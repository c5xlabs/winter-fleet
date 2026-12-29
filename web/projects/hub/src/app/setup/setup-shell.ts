import { changesTotal } from '../core/config-history/config-history.model';
import { ChangeDetectionStrategy, Component, Directive, computed, viewChild } from '@angular/core';
import { RouterLink, RouterLinkActive, RouterOutlet } from '@angular/router';
import { AppLink } from 'fleet/shell';
import { KitTab, KitTabStrip } from 'fleet/kit';

import { can, injectMeQuery } from '../core/auth/me.query';
import { setupSections, type SetupSectionKey } from '../core/sections.model';
import { injectDomainUrgenciesQuery } from '../core/urgencies.query';
import { injectProjectDomainsQuery } from '../core/projects.query';
import { tabCount } from '../core/tab-count';
import { linkedTabCount, liveUrgencyCount } from './setup-shell.model';
import { injectConfigChangesQuery } from './changes/changes.query';
import { injectCredentialsQuery } from './credentials/credentials.query';
import { injectForgeListQuery } from './forges/forges.query';
import { projectTabCount } from './projects/projects.model';
import { injectLensLinks } from './projects/lens-links';
import { injectRepositoryListQuery } from './repositories/repositories.query';
import { injectSecretsQuery } from './secrets/secrets.query';
import { injectWorkSourcesQuery } from './work-sources/work-sources.query';
import { workSourceKey } from './work-sources/work-sources.model';

/** Mount these observers only while the caller can open their tabs. */
@Directive({ selector: '[appTenantCounts]' })
class TenantCounts {
  readonly forgesQuery = injectForgeListQuery(() => false);
  readonly credentialsQuery = injectCredentialsQuery(() => false);
  readonly secretsQuery = injectSecretsQuery(() => false);
}

/**
 * The Setup group's tab row over its child routes, one tab per {@link setupSections} entry so each is a deep link. Each
 * tab counts what it holds once its read answers; under a project lens, Work sources and Repositories count what that
 * project links. Changes counts every change the lens selects — the change log's own `total`, read off its first page
 * (the cache entry the Changes tab reads).
 */
@Component({
  selector: 'app-setup-shell',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [TenantCounts, AppLink, KitTab, KitTabStrip, RouterLink, RouterLinkActive, RouterOutlet],
  templateUrl: './setup-shell.html',
  styleUrl: './setup-shell.css',
})
export class SetupShell {
  private readonly projectsQuery = injectProjectDomainsQuery();
  private readonly urgenciesQuery = injectDomainUrgenciesQuery();
  private readonly sourcesQuery = injectWorkSourcesQuery(() => false);
  private readonly repositoriesQuery = injectRepositoryListQuery(() => false);
  private readonly me = injectMeQuery();
  protected readonly tenantWide = computed(() => can(this.me.data(), 'fleet:view'));
  private readonly tenantCounts = viewChild(TenantCounts);
  private readonly sourceLinks = injectLensLinks('source');
  private readonly repositoryLinks = injectLensLinks('repository');
  private readonly changesQuery = injectConfigChangesQuery();

  protected readonly sections = computed(() => setupSections(this.tenantWide()));

  /** Each tab's count, keyed by its section key; `null` while the read has not answered. */
  protected readonly counts = computed<Readonly<Record<SetupSectionKey, number | null>>>(() => ({
    projects: projectTabCount(this.projectsQuery.data(), this.me.data()),
    urgencies: liveUrgencyCount(this.urgenciesQuery.data()),
    'work-sources': linkedTabCount(this.sourcesQuery.data(), workSourceKey, this.sourceLinks.names()),
    repositories: linkedTabCount(this.repositoriesQuery.data(), (repository) => repository.id, this.repositoryLinks.names()),
    forges: tabCount(this.tenantCounts()?.forgesQuery.data()),
    credentials: tabCount(this.tenantCounts()?.credentialsQuery.data()?.credentials),
    secrets: tabCount(this.tenantCounts()?.secretsQuery.data()),
    changes: changesTotal(this.changesQuery.data()?.pages),
  }));
}

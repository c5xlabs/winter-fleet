import { ChangeDetectionStrategy, Component, computed, inject } from '@angular/core';
import { RouterLink } from '@angular/router';
import { injectRunnerHostNames } from 'fleet/core';
import { KitBackBar } from 'fleet/kit';
import { ViewportService } from 'fleet/viewport';
import { AppLink } from 'fleet/shell';
import { injectQueryFilters, injectRouteParam } from '../core/route-state';
import { injectTenantView } from '../core/auth/me.query';
import { injectHostFactsQuery } from '../core/hosts.query';
import { eventRunnerFilter } from './events-panel.model';
import { EventDetailView } from './event-detail-view';
import { detailState, eventTarget, findEvent } from './event-detail.model';
import { narrowEventSeverity } from './event-log.domain';
import { injectHubEventsQuery } from './events.query';

@Component({
  selector: 'app-event-detail-page',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [EventDetailView, KitBackBar, AppLink, RouterLink],
  templateUrl: './event-detail-page.html',
  styleUrl: './event-detail-page.css',
})
export class EventDetailPage {
  private readonly filters = injectQueryFilters();
  private readonly tenantView = injectTenantView();
  private readonly runnerId = computed(() => eventRunnerFilter(this.tenantView(), this.filters.read('runner')));
  private readonly id = injectRouteParam('eventId');
  private readonly query = injectHubEventsQuery(() => ({
    actor: this.filters.read('actor'),
    severity: narrowEventSeverity(this.filters.read('severity') ?? ''),
    runnerId: this.runnerId(),
    target: eventTarget(this.id(), this.filters.read('at'), this.filters.read('kind'), this.filters.read('eventChunk')),
    chunkId: this.filters.read('chunk'),
  }));
  protected readonly hosts = injectRunnerHostNames();
  private readonly hostsQuery = injectHostFactsQuery(undefined, this.tenantView);
  protected readonly hostMemberships = computed(() => this.hostsQuery.data() ?? []);
  protected readonly viewport = inject(ViewportService);
  protected readonly event = computed(() => findEvent(
    this.query.data() ?? [], this.id(), this.filters.read('at'), this.filters.read('kind'),
    this.filters.read('eventChunk'),
  ));
  protected readonly state = computed(() => detailState(this.query, this.event()));
  protected readonly backParams = computed(() => ({
    actor: this.filters.read('actor'),
    severity: this.filters.read('severity'), runner: this.runnerId(), chunk: this.filters.read('chunk'),
  }));
}

import { ChangeDetectionStrategy, Component, computed, inject, input } from '@angular/core';
import { type ChunkDetailAggregate, injectHubChunkActsQuery } from 'fleet/chunk-page';
import { asyncState } from 'fleet/core';
import { VIEWER_SCOPE } from '../../core/auth/me.query';
import { ChunkRunAs } from './chunk-run-as';
import { ChunkPeople } from '../chunk-dock/chunk-people';

/** Mount the hub-only acts read with General, including when entered from Glance. */
@Component({
  selector: 'app-chunk-people-section',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [ChunkPeople, ChunkRunAs],
  templateUrl: './chunk-people-section.html',
})
export class ChunkPeopleSection {
  readonly detail = input.required<ChunkDetailAggregate>();
  protected readonly acts = injectHubChunkActsQuery(() => this.detail().chunk_id, inject(VIEWER_SCOPE));
  protected readonly actsState = computed(() => asyncState(this.acts, this.acts.data()?.length === 0));
}

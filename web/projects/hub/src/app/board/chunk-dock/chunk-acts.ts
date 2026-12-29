import { ChangeDetectionStrategy, Component, input, output } from '@angular/core';
import { FleetWhen } from 'fleet/core';
import { KitAsyncState, type KitAsyncStateValue, KitButton, KitErrorLine, KitPanel } from 'fleet/kit';
import type { ChunkAct } from './chunk-acts.domain';

@Component({
  selector: 'app-chunk-acts',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [FleetWhen, KitAsyncState, KitButton, KitErrorLine, KitPanel],
  templateUrl: './chunk-acts.html',
})
export class ChunkActs {
  readonly acts = input.required<readonly ChunkAct[]>();
  readonly state = input.required<KitAsyncStateValue>();
  readonly hasMore = input.required<boolean>();
  readonly loadingMore = input.required<boolean>();
  readonly failedMore = input.required<boolean>();
  readonly loadMore = output<void>();
}

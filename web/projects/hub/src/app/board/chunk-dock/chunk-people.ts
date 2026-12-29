import { ChangeDetectionStrategy, Component, input, output } from '@angular/core';
import type { ChunkAct, ChunkDetailAggregate } from 'fleet/chunk-page';
import { formatAbsolute, openWord } from 'fleet/core';
import { KitAsyncState, type KitAsyncStateValue, KitButton, KitErrorLine, KitPanel } from 'fleet/kit';

@Component({
  selector: 'app-chunk-people',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [KitAsyncState, KitButton, KitErrorLine, KitPanel],
  templateUrl: './chunk-people.html',
  styleUrl: './chunk-people.css',
})
export class ChunkPeople {
  readonly detail = input.required<Pick<ChunkDetailAggregate, 'accountable' | 'awaitingPerson' | 'accountableHistory'>>();
  protected readonly openWord = openWord;
  protected readonly formatAbsolute = formatAbsolute;
  readonly acts = input<readonly ChunkAct[]>();
  readonly actsState = input<KitAsyncStateValue>('loading');
  readonly moreActs = input(false);
  readonly olderActsDisabled = input(false);
  readonly olderActs = output<void>();
}

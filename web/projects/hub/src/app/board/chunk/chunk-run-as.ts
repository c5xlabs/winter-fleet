import { ChangeDetectionStrategy, Component, input } from '@angular/core';
import type { ChunkDetailAggregate } from 'fleet/chunk-page';
import { KitErrorLine } from 'fleet/kit';
import { RunAs } from '../../core/run-as/run-as';
import { injectChunkRunAsMutation } from '../chunks/run-as.mutations';

@Component({
  selector: 'app-chunk-run-as',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [RunAs, KitErrorLine],
  templateUrl: './chunk-run-as.html',
})
export class ChunkRunAs {
  readonly detail = input.required<ChunkDetailAggregate>();
  protected readonly change = injectChunkRunAsMutation();
}

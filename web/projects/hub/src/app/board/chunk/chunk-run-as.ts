import { ChangeDetectionStrategy, Component, computed, input } from '@angular/core';
import type { ChunkDetailAggregate } from 'fleet/chunk-page';
import { errorMessage, injectPendingMutationVariables, isPendingFor } from 'fleet/core';
import { KitErrorLine } from 'fleet/kit';
import { chunkRunAsMutationKey } from '../../core/mutation-keys';
import { RunAs } from '../../core/run-as/run-as';
import { type ChunkRunAsVars, injectChunkRunAsMutation } from '../chunks/run-as.mutations';

@Component({
  selector: 'app-chunk-run-as',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [RunAs, KitErrorLine],
  templateUrl: './chunk-run-as.html',
})
export class ChunkRunAs {
  readonly detail = input.required<ChunkDetailAggregate>();
  protected readonly change = injectChunkRunAsMutation();
  private readonly pendingChanges = injectPendingMutationVariables<ChunkRunAsVars>(chunkRunAsMutationKey);

  /** Whether a change to this chunk is in flight; another chunk's leaves the control usable. */
  protected readonly pending = computed(() =>
    isPendingFor(this.pendingChanges(), (vars) => vars.chunkId === this.detail().chunk_id),
  );

  /** Why this chunk's last change failed, or `null`. */
  protected readonly error = computed(() =>
    this.change.isError() && this.change.variables().chunkId === this.detail().chunk_id
      ? errorMessage(this.change.error(), 'Could not change who this chunk runs as.')
      : null,
  );
}

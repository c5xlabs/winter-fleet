import { ChangeDetectionStrategy, Component, computed, input, signal } from '@angular/core';
import type { ChunkDetailAggregate } from 'fleet/chunk-page';
import { injectPendingMutationVariables, isPendingFor } from 'fleet/core';
import { KitErrorLine } from 'fleet/kit';
import type { RunAsSelection } from '../../core/run-as.domain';
import { chunkRunAsMutationKey } from '../../core/mutation-keys';
import { RunAs } from '../../core/run-as/run-as';
import { type ChunkRunAsVars, injectChunkRunAsMutation } from '../chunks/run-as.mutations';
import { type RunAsFailures, withoutRunAsFailure, withRunAsFailure } from './chunk-run-as.model';

@Component({
  selector: 'app-chunk-run-as',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [RunAs, KitErrorLine],
  templateUrl: './chunk-run-as.html',
})
export class ChunkRunAs {
  readonly detail = input.required<ChunkDetailAggregate>();
  private readonly change = injectChunkRunAsMutation();
  private readonly pendingChanges = injectPendingMutationVariables<ChunkRunAsVars>(chunkRunAsMutationKey);

  /** Whether a change to this chunk is in flight; another chunk's leaves the control usable. */
  protected readonly pending = computed(() =>
    isPendingFor(this.pendingChanges(), (vars) => vars.chunkId === this.detail().chunk_id),
  );

  private readonly failures = signal<RunAsFailures>(new Map());

  /** Why this chunk's last change failed, if it did. */
  protected readonly error = computed(() => this.failures().get(this.detail().chunk_id));

  /** Changes who the chunk runs as. The failure is read off the change's own promise: the mutation's state and
   * callbacks follow only its latest call, which may by then be another chunk's. */
  protected choose(chunkId: string, runAs: RunAsSelection): void {
    this.failures.update((failures) => withoutRunAsFailure(failures, chunkId));
    this.change.mutateAsync({ chunkId, runAs }).catch((error: unknown) =>
      this.failures.update((failures) => withRunAsFailure(failures, chunkId, error)));
  }
}

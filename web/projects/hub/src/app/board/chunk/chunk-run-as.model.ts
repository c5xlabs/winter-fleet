import { errorMessage } from 'fleet/core';

/** Why each chunk's last run-as change failed, by chunk id; a chunk whose last change did not fail is absent. */
export type RunAsFailures = ReadonlyMap<string, string>;

/** `failures` with `chunkId`'s set to what `error` says. */
export function withRunAsFailure(failures: RunAsFailures, chunkId: string, error: unknown): RunAsFailures {
  return new Map(failures).set(chunkId, errorMessage(error, 'Could not change who this chunk runs as.'));
}

/** `failures` without `chunkId`'s. */
export function withoutRunAsFailure(failures: RunAsFailures, chunkId: string): RunAsFailures {
  return new Map([...failures].filter(([id]) => id !== chunkId));
}

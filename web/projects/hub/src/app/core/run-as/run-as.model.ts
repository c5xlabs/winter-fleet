import type { RunAsCurrent } from '../run-as.domain';
import { runAsOption } from './run-as.translate';

export function savedOption(current: RunAsCurrent | null | undefined) {
  return current ? runAsOption(current) : null;
}

export function selectedRequest(options: readonly ReturnType<typeof runAsOption>[] | undefined, value: string) {
  return options?.find(option => option.value === value)?.request;
}

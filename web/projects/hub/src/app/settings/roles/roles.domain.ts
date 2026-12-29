import type { Open } from 'fleet/core';
import type { Permission } from '../../core/auth/session.domain';

export interface Role {
  readonly id: string;
  readonly name: string;
  readonly revision: number;
  readonly admin: boolean;
  readonly verbs: readonly Open<Permission>[];
  readonly editable: readonly Permission[];
  readonly holders: readonly string[] | null;
}

export interface Verb {
  readonly verb: Open<Permission>;
  readonly help: string;
  readonly area: string;
}

export type RoleChange =
  | { kind: 'create'; name: string }
  | { kind: 'rename'; role: Role; name: string }
  | { kind: 'toggle'; role: Role; verb: Permission; checked: boolean }
  | { kind: 'move'; role: Role; target: string }
  | { kind: 'remove'; role: Role };

import { ChangeDetectionStrategy, Component, computed, input, output, signal } from '@angular/core';
import {
  KitAsyncState, type KitAsyncStateValue, KitButton, KitCheckbox, KitErrorLine, KitTextInput,
} from 'fleet/kit';
import { KitConfirmDialog } from 'fleet/kit/dialog';
import { KitSelect } from 'fleet/kit/select';
import type { Role, RoleChange, Verb } from './roles.domain';
import { type Column, type Failure, holds } from './roles.model';

@Component({
  selector: 'app-roles-grid',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [KitAsyncState, KitButton, KitCheckbox, KitConfirmDialog, KitErrorLine, KitSelect, KitTextInput],
  templateUrl: './roles-grid.html',
  styleUrl: './roles-grid.css',
})
export class RolesGrid {
  readonly roles = input.required<readonly Column[]>();
  readonly verbs = input.required<readonly Verb[]>();
  readonly manager = input.required<boolean>();
  readonly state = input.required<KitAsyncStateValue>();
  readonly creating = input(false);
  readonly failures = input<readonly Failure[]>([]);
  protected readonly holds = holds;
  readonly changeRole = output<RoleChange>();

  protected readonly newName = signal('');
  protected readonly selected = signal<string | null>(null);
  protected readonly current = computed(() => this.roles().find(role => role.id === this.selected()));
  protected readonly baseline = signal<Role | null>(null);
  protected readonly name = signal('');
  protected readonly target = signal('');
  protected readonly removing = signal<Role | null>(null);
  protected readonly destinations = computed(() => [
    { value: '', label: 'Choose a role' },
    ...this.roles().filter(role => role.id !== this.selected()).map(role => ({ value: role.id, label: role.name })),
  ]);

  protected inspect(role: Role): void {
    this.selected.set(role.id);
    this.baseline.set(null);
    this.target.set('');
  }

  protected startRename(role: Role): void {
    this.baseline.set(role);
    this.name.set(role.name);
  }

  saved(change: RoleChange): void {
    if (change.kind === 'create') this.newName.set('');
    if (change.kind === 'rename' && change.role === this.baseline()) this.baseline.set(null);
    if (change.kind === 'move' && change.role.id === this.selected()) this.target.set('');
  }
}

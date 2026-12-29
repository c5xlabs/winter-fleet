import { ChangeDetectionStrategy, Component, computed, signal } from '@angular/core';
import { asyncStateOf, injectPendingMutationVariables } from 'fleet/core';
import { injectMeQuery } from '../../core/auth/me.query';
import { can } from '../../core/auth/session.domain';
import { changeRoleKey } from '../../core/mutation-keys';
import type { RoleChange } from './roles.domain';
import { RolesGrid } from './roles-grid';
import { clearFailure, changeFailure, columns, creatingRole, type Failure } from './roles.model';
import { injectRoleChangeMutation } from './roles.mutations';
import { injectRolesQuery } from './roles.query';
import { holderRefusals } from './roles.translate';

@Component({
  selector: 'app-roles-page',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [RolesGrid],
  templateUrl: './roles.page.html',
  styleUrl: './roles.page.css',
})
export class RolesPage {
  protected readonly query = injectRolesQuery();
  private readonly me = injectMeQuery();
  private readonly mutation = injectRoleChangeMutation();
  private readonly pending = injectPendingMutationVariables<RoleChange>(changeRoleKey);
  protected readonly state = computed(() => asyncStateOf([this.query, this.me], this.query.data()?.roles.length === 0));
  protected readonly manager = computed(() => can(this.me.data(), 'user:manage'));
  protected readonly roles = computed(() => columns(this.query.data()?.roles ?? [], this.pending()));
  protected readonly creating = computed(() => creatingRole(this.pending()));
  protected readonly failures = signal<Failure[]>([]);

  protected async save(change: RoleChange, grid: RolesGrid): Promise<void> {
    this.failures.update(items => clearFailure(items, change));
    try {
      await this.mutation.mutateAsync(change);
    } catch (error) {
      this.failures.update(items => [...items, changeFailure(change, error, holderRefusals(error))]);
      return;
    }
    grid.saved(change);
  }
}

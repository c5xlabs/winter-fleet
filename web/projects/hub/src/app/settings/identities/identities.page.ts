import { ChangeDetectionStrategy, Component, computed, signal } from '@angular/core';
import { asyncStateOf, errorMessage, injectPendingMutationVariables } from 'fleet/core';
import { KitAsyncState, KitErrorLine } from 'fleet/kit';
import { KitConfirmDialog } from 'fleet/kit/dialog';
import { changeIdentityKey } from '../../core/mutation-keys';
import { identityKey, pendingIds, withoutDraft } from './identities.model';
import { injectMeQuery } from '../../core/auth/me.query';
import { injectGrantProjectsQuery } from '../grant-projects.query';
import { type AutomationIdentity, type IdentityChange, type IdentityDraft, managedAreas } from './identities.domain';
import { injectGrantRolesQuery } from '../grant-roles.query';
import { injectIdentitiesQuery } from './identities.query';
import { injectIdentityMutation } from './identities.mutations';
import { IdentitiesList } from './identities-list';

@Component({
  selector: 'app-identities-page',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [KitAsyncState, KitConfirmDialog, KitErrorLine, IdentitiesList],
  templateUrl: './identities.page.html',
  styleUrl: './identities.page.css',
})
export class IdentitiesPage {
  protected readonly identities = injectIdentitiesQuery();
  protected readonly roles = injectGrantRolesQuery();
  private readonly projects = injectGrantProjectsQuery();
  private readonly me = injectMeQuery();
  protected readonly state = computed(() => asyncStateOf([this.identities, this.roles, this.projects, this.me], false));
  protected readonly areas = computed(() => managedAreas(this.me.data(), this.projects.data() ?? []));
  private readonly change = injectIdentityMutation();
  private readonly changes = injectPendingMutationVariables<IdentityChange>(changeIdentityKey);
  protected readonly pending = computed(() => pendingIds(this.changes()));
  protected readonly failures = signal(new Map<string | null, string>());
  protected readonly removing = signal<AutomationIdentity | null>(null);
  protected readonly drafts = signal<readonly IdentityDraft[]>([]);

  protected async submit(change: IdentityChange): Promise<void> {
    const id = identityKey(change);
    this.failures.update(errors => {
      const next = new Map(errors);
      next.delete(id);
      return next;
    });
    try {
      await this.change.mutateAsync(change);
      this.drafts.update(all => withoutDraft(all, id));
    } catch (error) {
      this.failures.update(errors => new Map(errors).set(id, errorMessage(error, 'Could not change the identity.')));
    }
  }

  protected remove(identity: AutomationIdentity): void {
    this.removing.set(null);
    void this.submit({ remove: identity.id });
  }
}

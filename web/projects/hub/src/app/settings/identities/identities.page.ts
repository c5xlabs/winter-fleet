import { ChangeDetectionStrategy, Component, computed, signal } from '@angular/core';
import { asyncStateOf, errorMessage } from 'fleet/core';
import { KitAsyncState, KitErrorLine } from 'fleet/kit';
import { KitConfirmDialog } from 'fleet/kit/dialog';
import { injectMeQuery } from '../../core/auth/me.query';
import { injectProjectDomainsQuery } from '../../core/projects.query';
import { type AutomationIdentity, type IdentityDraft, managedAreas } from './identities.domain';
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
  private readonly projects = injectProjectDomainsQuery();
  private readonly me = injectMeQuery();
  protected readonly state = computed(() => asyncStateOf([this.identities, this.roles, this.projects, this.me], false));
  protected readonly areas = computed(() => managedAreas(this.me.data(), this.projects.data() ?? []));
  protected readonly change = injectIdentityMutation();
  protected readonly failure = computed(() => this.change.error() &&
    errorMessage(this.change.error(), 'Could not change the identity.'));
  protected readonly removing = signal<AutomationIdentity | null>(null);
  protected readonly draft = signal<IdentityDraft | null>(null);

  protected save(value: IdentityDraft): void {
    this.change.mutate(value, { onSuccess: () => this.draft.set(null) });
  }

  protected remove(identity: AutomationIdentity): void {
    this.removing.set(null);
    this.change.mutate({ remove: identity.id });
  }
}

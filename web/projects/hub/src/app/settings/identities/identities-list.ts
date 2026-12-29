import { ChangeDetectionStrategy, Component, computed, input, model, output } from '@angular/core';
import { KitButton, KitTextInput } from 'fleet/kit';
import { KitSelect } from 'fleet/kit/select';
import { GrantLabel } from '../grant-label';
import { type AutomationIdentity, type Choice, type IdentityDraft, availableRoles } from './identities.domain';

@Component({
  selector: 'app-identities-list',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [GrantLabel, KitButton, KitTextInput, KitSelect],
  templateUrl: './identities-list.html',
  styleUrl: './identities-list.css',
})
export class IdentitiesList {
  readonly rows = input.required<readonly AutomationIdentity[]>();
  readonly areas = input.required<readonly Choice[]>();
  readonly roles = input.required<readonly Choice[]>();
  readonly pending = input(false);
  readonly draft = model<IdentityDraft | null>(null);
  readonly save = output<IdentityDraft>();
  readonly remove = output<AutomationIdentity>();

  protected readonly choices = computed(() => {
    const draft = this.draft();
    return availableRoles(this.roles(), this.rows().find(row => row.id === draft?.id), draft?.projectId ?? '');
  });

  protected readonly valid = computed(() => {
    const draft = this.draft();
    return !!draft?.name.trim() && this.choices().some(role => role.value === draft.roleId)
      && this.areas().some(area => area.value === draft.projectId);
  });

  protected create(): void {
    this.draft.set({ id: null, name: '', projectId: this.areas()[0].value, roleId: '' });
  }

  protected update(patch: Partial<IdentityDraft>): void {
    this.draft.update(draft => draft && { ...draft, ...patch });
  }
}

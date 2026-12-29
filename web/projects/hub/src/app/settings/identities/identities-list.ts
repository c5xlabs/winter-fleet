import { ChangeDetectionStrategy, Component, input, model, output } from '@angular/core';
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
  readonly pending = input<ReadonlySet<string | null>>(new Set());
  readonly drafts = model<readonly IdentityDraft[]>([]);
  readonly save = output<IdentityDraft>();
  readonly remove = output<AutomationIdentity>();

  protected choices(draft: IdentityDraft) {
    return availableRoles(this.roles(), draft.id === null ? undefined : draft.original, draft.projectId);
  }

  protected valid(draft: IdentityDraft): boolean {
    return !!draft.name.trim() && this.choices(draft).some(role => role.value === draft.roleId)
      && this.areas().some(area => area.value === draft.projectId);
  }

  protected editing(id: string | null): boolean {
    return this.drafts().some(draft => draft.id === id);
  }

  protected start(row?: AutomationIdentity): void {
    const draft: IdentityDraft = row ? { ...row, original: row }
      : { id: null, name: '', projectId: this.areas()[0].value, roleId: '' };
    this.drafts.update(all => [...all, draft]);
  }

  protected cancel(value: IdentityDraft): void {
    this.drafts.update(all => all.filter(draft => draft !== value));
  }

  protected update(value: IdentityDraft, patch: Partial<Pick<IdentityDraft, 'name' | 'roleId' | 'projectId'>>): void {
    this.drafts.update(all => all.map(draft => draft === value ? { ...draft, ...patch } : draft));
  }
}

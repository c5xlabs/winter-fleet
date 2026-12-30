import { ChangeDetectionStrategy, Component, computed, input, linkedSignal, output, untracked } from '@angular/core';
import { disabled, form, FormField, required, validate } from '@angular/forms/signals';
import { KitButton, KitField, KitNumberInput, KitTextInput } from 'fleet/kit';
import { KitSelect } from 'fleet/kit/select';
import { keyChoiceId, keyChoiceLabel, type KeyChoices, type KeyView, type NewKey } from './keys.domain';

@Component({
  selector: 'app-key-form',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [FormField, KitButton, KitField, KitNumberInput, KitSelect, KitTextInput],
  templateUrl: './key-form.html',
  styleUrl: './key-form.css',
})
export class KeyForm {
  readonly choices = input.required<KeyChoices>();
  readonly replacing = input<KeyView | null>(null);
  readonly busy = input(false);
  readonly submitLabel = input('Create key');
  readonly submitted = output<NewKey>();
  readonly cancelled = output<void>();

  protected readonly options = computed(() => [...this.choices().grants, ...this.choices().identities]
    .map(choice => ({ value: keyChoiceId(choice), label: keyChoiceLabel(choice), choice })));
  private readonly draft = linkedSignal(() => {
    const old = this.replacing();
    // Refreshed choices constrain the draft but must never overwrite an operator's edits.
    const days = untracked(() => this.choices().defaultDays);
    return { name: old?.name ?? '', choice: old ? keyChoiceId(old.actsAs) : '', days: String(days) };
  });
  protected readonly fields = form(this.draft, path => {
    disabled(path, () => this.busy());
    disabled(path.name, () => !!this.replacing());
    validate(path.name, ({ value }) => {
      const length = [...value().trim()].length;
      return length && length <= 64 ? null : { kind: 'name', message: 'Enter a name of 1 to 64 characters.' };
    });
    required(path.choice, { message: 'Choose a role and area or an identity.' });
    validate(path.days, ({ value }) => {
      const days = Number(value());
      return Number.isInteger(days) && days > 0 && days <= this.choices().longestDays
        ? null : { kind: 'days', message: `Enter 1 to ${this.choices().longestDays} days.` };
    });
  });
  protected readonly selected = computed(() => this.options().find(option => option.value === this.draft().choice));

  protected submit(): void {
    const selected = this.selected();
    if (!selected || this.busy() || !this.fields().valid()) return;
    this.submitted.emit({
      name: this.draft().name.trim(),
      actsAs: selected.choice,
      expiresInDays: Number(this.draft().days),
      replaces: this.replacing()?.id ?? null,
    });
  }
}

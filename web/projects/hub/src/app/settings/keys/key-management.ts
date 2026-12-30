import { ChangeDetectionStrategy, Component, computed, input, signal } from '@angular/core';
import { asyncState, createCopyFlash, errorMessage, injectPendingMutationVariables } from 'fleet/core';
import { revokeAccessKey } from '../../core/mutation-keys';
import { KitAsyncState, KitButton, KitErrorLine, KitPanel } from 'fleet/kit';
import { KitConfirmDialog } from 'fleet/kit/dialog';
import { KeyForm } from './key-form';
import { KeyList } from './key-list';
import type { KeyView } from './keys.domain';
import { issueError, withRevocations } from './keys.model';
import { injectKeyMutation, injectRevokeKeyMutation } from './keys.mutations';
import { injectKeyChoicesQuery, injectKeysQuery } from './keys.query';

@Component({
  selector: 'app-key-management',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [KeyForm, KeyList, KitAsyncState, KitButton, KitConfirmDialog, KitErrorLine, KitPanel],
  templateUrl: './key-management.html',
  styleUrl: './key-management.css',
})
export class KeyManagement {
  readonly tenant = input(false);
  protected readonly keys = injectKeysQuery(this.tenant);
  protected readonly state = computed(() => asyncState(this.keys, false));
  protected readonly readError = computed(() => errorMessage(this.keys.error(), 'Could not load access keys.'));
  protected readonly editing = signal<{ replacing: KeyView | null } | null>(null);
  protected readonly choices = injectKeyChoicesQuery(computed(() => this.editing() !== null));
  protected readonly choiceState = computed(() => asyncState(this.choices, false));
  protected readonly revoking = signal<KeyView | null>(null);
  private readonly removal = injectRevokeKeyMutation();
  private readonly pending = injectPendingMutationVariables<string>(revokeAccessKey);
  protected readonly rows = computed(() => withRevocations(this.keys.data() ?? [], this.pending()));
  protected readonly removalErrors = signal(new Map<string, string>());
  protected readonly value = signal<string | null>(null);
  protected readonly clipboard = signal(createCopyFlash());
  protected readonly change = injectKeyMutation(value => {
    this.editing.set(null);
    this.clipboard.set(createCopyFlash());
    this.value.set(value);
  });
  protected readonly failure = computed(() => issueError(this.change.error()));

  protected edit(replacing: KeyView | null): void {
    this.change.reset();
    this.editing.set({ replacing });
  }

  protected async revoke(id: string): Promise<void> {
    this.revoking.set(null);
    this.removalErrors.update(errors => {
      const next = new Map(errors);
      next.delete(id);
      return next;
    });
    try {
      await this.removal.mutateAsync(id);
    } catch (error) {
      this.removalErrors.update(errors => new Map(errors).set(id, errorMessage(error, 'Could not revoke the key.')));
    }
  }
}

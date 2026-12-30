import { DatePipe } from '@angular/common';
import { ChangeDetectionStrategy, Component, computed, signal } from '@angular/core';
import { disabled, form, FormField } from '@angular/forms/signals';
import { errorMessage } from 'fleet/core';
import { KitButton, KitField, KitTextInput } from 'fleet/kit';
import { KitSelect } from 'fleet/kit/select';
import { injectTenantSwitch } from '../core/auth/tenant-switch';
import { KeyForm } from '../settings/keys/key-form';
import type { NewKey } from '../settings/keys/keys.domain';
import { injectKeyChoicesQuery } from '../settings/keys/keys.query';
import { injectDeviceDecision, injectDeviceLookup } from './activate.mutations';

@Component({
  selector: 'app-activate-page',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [DatePipe, FormField, KeyForm, KitButton, KitField, KitSelect, KitTextInput],
  templateUrl: './activate-page.html',
  styleUrl: './activate-page.css',
})
export class ActivatePage {
  protected readonly tenant = injectTenantSwitch();
  protected readonly tenants = computed(() => this.tenant.memberships().map(t => ({ value: t.tenant_id, label: t.name })));
  protected readonly lookup = injectDeviceLookup();
  protected readonly decision = injectDeviceDecision();
  protected readonly draft = signal({ code: '', grant: '' });
  protected readonly fields = form(this.draft, path => {
    disabled(path.code, () => this.lookup.isPending());
    disabled(path.grant, () => this.decision.isPending());
  });
  protected readonly grants = [{ value: 'session', label: 'Sign in' }, { value: 'key', label: 'Access key' }];
  protected readonly choices = injectKeyChoicesQuery(computed(() => this.draft().grant === 'key'));
  protected readonly message = computed(() => {
    const error = this.lookup.error() ?? this.decision.error() ?? (this.draft().grant === 'key' && this.choices.error());
    return error ? errorMessage(error, 'Could not complete the request.') : null;
  });

  protected approve(id: string, key?: NewKey): void {
    const tenant = this.tenant.current()?.tenant_id;
    if (this.decision.isPending()) return;
    if (key && tenant && this.draft().grant === 'key') this.decision.mutate({ id, decision: { tenant, key } });
    else if (!key && this.draft().grant === 'session') this.decision.mutate({ id, decision: 'session' });
  }

  protected reset(): void {
    this.lookup.reset();
    this.decision.reset();
    this.fields().reset({ code: '', grant: '' });
  }
}

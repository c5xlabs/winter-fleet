import { formatAbsolute } from 'fleet/core';
import { ChangeDetectionStrategy, Component, computed, linkedSignal, signal } from '@angular/core';
import { disabled, form, FormField } from '@angular/forms/signals';
import { activationError, keyTenantId, tenantName, tenantOptions } from './activate.model';
import { KitButton, KitField, KitTextInput } from 'fleet/kit';
import { KitSelect } from 'fleet/kit/select';
import { injectTenantSwitch } from '../../../core/auth/tenant-switch';
import { KeyForm } from '../key-form';
import type { NewKey } from '../keys.domain';
import { injectKeyChoicesQuery } from '../keys.query';
import { injectDeviceDecision, injectDeviceLookup } from './activate.mutations';

@Component({
  selector: 'app-activate-page',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [FormField, KeyForm, KitButton, KitField, KitSelect, KitTextInput],
  templateUrl: './activate-page.html',
  styleUrl: './activate-page.css',
})
export class ActivatePage {
  protected readonly absolute = formatAbsolute;
  protected readonly tenant = injectTenantSwitch();
  protected readonly tenants = computed(() => tenantOptions(this.tenant.memberships()));
  protected readonly keyTenant = linkedSignal({
    source: this.tenant.memberships,
    computation: (memberships, previous): string => keyTenantId(memberships, this.tenant.current(), previous?.value),
  });
  protected readonly keyTenantName = computed(() => tenantName(this.tenant.memberships(), this.keyTenant()));
  protected readonly lookup = injectDeviceLookup();
  protected readonly decision = injectDeviceDecision();
  protected readonly draft = signal({ code: '', grant: '' });
  protected readonly fields = form(this.draft, path => {
    disabled(path.code, () => this.lookup.isPending());
    disabled(path.grant, () => this.decision.isPending());
  });
  protected readonly grants = [{ value: 'session', label: 'Sign in' }, { value: 'key', label: 'Access key' }];
  protected readonly choices = injectKeyChoicesQuery(
    computed(() => this.draft().grant === 'key' && !!this.keyTenant()), this.keyTenant,
  );
  protected readonly message = computed(() => {
    const error = this.lookup.error() ?? this.decision.error() ?? (this.draft().grant === 'key' && this.choices.error());
    return activationError(error);
  });

  protected approve(id: string, key?: NewKey): void {
    const tenant = this.keyTenant();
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

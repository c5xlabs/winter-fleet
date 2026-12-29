import { ChangeDetectionStrategy, Component, input, output, signal } from '@angular/core';
import { createCopyFlash } from 'fleet/core';
import { KitAsyncState, type KitAsyncStateValue, KitButton, KitErrorLine, KitTextInput } from 'fleet/kit';
import { KitSelect } from 'fleet/kit/select';
import { GrantLabel } from '../grant-label';
import type { InvitationChange } from './members.domain';
import type { Choice, invitationRows } from './members-page.model';

@Component({
  selector: 'app-member-invitations',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [GrantLabel, KitAsyncState, KitButton, KitErrorLine, KitSelect, KitTextInput],
  templateUrl: './member-invitations.html',
  styleUrl: './member-invitations.css',
})
export class MemberInvitations {
  readonly state = input.required<KitAsyncStateValue>();
  readonly invitations = input.required<ReturnType<typeof invitationRows>>();
  readonly areas = input.required<readonly Choice[]>();
  readonly roles = input.required<readonly Choice[]>();
  readonly creating = input(false);
  readonly errors = input<ReadonlyMap<string, string>>(new Map());
  readonly link = input<string | null>(null);
  readonly changeInvitation = output<InvitationChange>();
  readonly dismissLink = output<void>();
  protected readonly email = signal('');
  protected readonly area = signal('');
  protected readonly role = signal('');
  protected readonly clipboard = createCopyFlash();

  protected invite(): void {
    this.changeInvitation.emit({ kind: 'create', email: this.email().trim(), area: this.area(), roleId: this.role() });
  }
}

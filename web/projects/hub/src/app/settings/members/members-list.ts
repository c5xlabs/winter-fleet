import { type GrantChange, type Member, type MemberRole, canChangeRole, canRevoke, isOwnMember } from './members.domain';
import {
  ChangeDetectionStrategy,
  Component,
  ElementRef,
  Injector,
  afterNextRender,
  computed,
  effect,
  inject,
  input,
  output,
  signal,
  untracked,
} from '@angular/core';

import { FleetWhen } from 'fleet/core';
import { NgTemplateOutlet } from '@angular/common';
import { type KitAsyncStateValue, KitAsyncState, KitBadge, KitButton, KitErrorLine, KitTextInput } from 'fleet/kit';
import { type KitChipOption } from 'fleet/kit/chips';
import { KitSelect } from 'fleet/kit/select';
import { type Choice, type MemberRow, grantChoices, roleChoices } from './members-page.model';
import { GrantLabel } from '../grant-label';

/**
 * Each card offers either the legacy membership controls or per-area grants and independent membership removal.
 * The signed-in actor's own row stays read-only.
 *
 * The body is a list of cards; each card's role select and revoke button are ordinary Tab stops. A role pick disables
 * its card's controls while the change is in flight, and the browser drops focus from the disabled select; once the
 * card is no longer pending, focus returns to that select unless the user has moved it elsewhere meanwhile.
 */
@Component({
  selector: 'app-members-list',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [KitAsyncState, KitBadge, KitButton, KitSelect, KitTextInput, KitErrorLine, FleetWhen, GrantLabel, NgTemplateOutlet],
  templateUrl: './members-list.html',
  styleUrl: './members-list.css',
})
export class MembersList {
  /** The query state governing the list body. */
  readonly state = input.required<KitAsyncStateValue>();

  /** `GET /api/members`'s rows, each with the role its selector or static text shows. */
  readonly members = input<readonly MemberRow[]>([]);

  /** The list's accessible name. */
  readonly label = input('Members');

  /** The signed-in actor's own `userId` — their row renders read-only (the hub refuses changing your own). */
  readonly currentUserId = input<string | null>(null);

  /** The user ids a membership change is in flight for; each row's controls disable on its own id. */
  readonly pendingUserIds = input<readonly string[]>([]);
  readonly projectAccess = input(false);
  readonly roles = input<readonly Choice[]>([]);
  readonly areas = input<readonly Choice[]>([]);
  readonly rolesFailed = input(false);
  readonly projectsFailed = input(false);
  readonly grant = output<GrantChange>();
  protected readonly grantChoices = grantChoices;
  protected readonly username = signal('');
  protected readonly area = signal('');
  protected readonly roleId = signal('');
  private readonly addingId = signal<string | null>(null);
  protected readonly adding = computed(() => this.members().find(m => m.userId === this.addingId()) ?? null);

  protected availableAreas(member: Member | null): readonly Choice[] {
    return this.areas().filter(a => !member?.grants.some(g => g.area === a.value));
  }

  protected startAdding(member: Member | null): void {
    this.addingId.set(member?.userId ?? null);
    this.username.set(member?.username ?? '');
    this.area.set('');
    this.roleId.set('');
  }

  protected canAdd(): boolean {
    const username = this.username().trim();
    const member = this.members().find(m => m.username === username);
    return !!username && !this.pendingUserIds().includes(username)
      && (!member || (!this.isSelf(member) && !this.isPending(member)))
      && this.availableAreas(member ?? null).some(a => a.value === this.area())
      && this.roles().some(r => r.value === this.roleId());
  }

  protected addGrant(): void {
    if (!this.canAdd()) return;
    this.grant.emit({ userId: this.adding()?.userId ?? this.username().trim(), area: this.area(), roleId: this.roleId() });
    this.startAdding(null);
  }

  /** Fired with `{userId, role}` when a row's selector picks another role. */
  readonly changeRole = output<{ userId: string; role: MemberRole }>();

  /** Fired with the member whose revoke button was pressed. */
  readonly revoke = output<Member>();

  private readonly host = inject<ElementRef<HTMLElement>>(ElementRef);
  private readonly injector = inject(Injector);
  /** The card whose role was just picked, until its change settles — focus returns there if it was left adrift. */
  private refocusUserId: string | null = null;

  constructor() {
    effect(() => {
      const pending = this.pendingUserIds();
      untracked(() => {
        const userId = this.refocusUserId;
        if (userId === null || pending.includes(userId)) return;
        this.refocusUserId = null;
        afterNextRender(() => {
          const focused = document.activeElement;
          if (focused && focused !== document.body) return;
          this.roleSelect(userId)?.focus();
        }, { injector: this.injector });
      });
    });
  }

  private roleSelect(userId: string): HTMLElement | null {
    return this.host.nativeElement.querySelector<HTMLElement>(
      `[data-user-id="${CSS.escape(userId)}"] [data-testid="members-list-role-select"]`,
    );
  }

  protected canChangeRole(member: Member): boolean {
    return canChangeRole(member, this.currentUserId());
  }

  protected canRevoke(member: Member): boolean {
    if (this.projectAccess()) return !this.isSelf(member) && member.removable;
    return canRevoke(member, this.currentUserId());
  }

  protected isSelf(member: Member): boolean {
    return isOwnMember(member, this.currentUserId());
  }

  protected isPending(member: Member): boolean {
    return this.pendingUserIds().includes(member.userId) || this.pendingUserIds().includes(member.username);
  }

  protected roleOptions(member: Member): readonly KitChipOption[] {
    const options = roleChoices(member).map((role) => ({ value: role, label: role }));
    return typeof member.role === 'string' ? options : [{ value: member.role.raw, label: member.role.raw }, ...options];
  }

  protected onRoleChange(member: Member, role: string): void {
    const chosen = roleChoices(member).find((r) => r === role);
    if (chosen === undefined || chosen === member.role) return;
    this.refocusUserId = member.userId;
    this.changeRole.emit({ userId: member.userId, role: chosen });
  }
}

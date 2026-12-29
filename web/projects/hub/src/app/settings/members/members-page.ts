import type { GrantChange, InvitationChange, Member, MemberRole } from './members.domain';
import { ChangeDetectionStrategy, Component, computed, inject, signal } from '@angular/core';

import { asyncState, FlagStore, injectPendingMutationVariables, isPendingFor } from 'fleet/core';
import { KitErrorLine } from 'fleet/kit';
import { MemberRemoval } from './member-removal';
import { MemberInvitations } from './member-invitations';
import { injectGrantProjectsQuery } from '../grant-projects.query';
import { can, injectMeQuery } from '../../core/auth/me.query';
import { memberGrantMutationKey, memberInvitationMutationKey, memberRoleMutationKey, revokeMemberMutationKey } from '../../core/mutation-keys';
import { MembersList } from './members-list';
import { injectGrantRolesQuery } from '../grant-roles.query';
import { injectMemberInvitationsQuery, injectMembersQuery, injectMemberWorkQuery } from './members.query';
import {
  type MemberRoleVars,
  type RevokeMemberVars,
  injectMemberGrantMutation,
  injectMemberInvitationMutation,
  injectMemberRoleMutation,
  injectRevokeMemberMutation,
} from './members.mutations';
import {
  handoverChoices, invitationKey, invitationLink, invitationRows, managedAreas, memberChangeErrorText, memberRows, pendingMemberIds, revokePrompt,
} from './members-page.model';

/**
 * The `/settings/members` route — the members of the tenant the board acts in. A container composing the presentational
 * {@link MembersList} (`bzh:frontend-container-presentational`) from `GET /api/members` and `/api/me` (the actor's own
 * id, so their row stays read-only).
 *
 * A change the hub refuses is this page's own error line (`members-page.spec.ts`). A revocation asks first.
 */
@Component({
  selector: 'app-members-page',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [MembersList, MemberRemoval, MemberInvitations, KitErrorLine],
  templateUrl: './members-page.html',
  styleUrl: './members-page.css',
})
export class MembersPage {
  protected readonly membersQuery = injectMembersQuery();
  private readonly meQuery = injectMeQuery();
  private readonly flags = inject(FlagStore);
  protected readonly projectAccess = computed(() => this.flags.on('project-access'));
  protected readonly roles = injectGrantRolesQuery(this.projectAccess);
  protected readonly projects = injectGrantProjectsQuery(this.projectAccess);
  protected readonly areas = computed(() => managedAreas(this.meQuery.data(), this.projects.data() ?? []));
  protected readonly canInvite = computed(() => this.projectAccess() && can(this.meQuery.data(), 'user:manage'));
  protected readonly invitations = injectMemberInvitationsQuery(this.canInvite);
  protected readonly inviteMutation = injectMemberInvitationMutation();
  private readonly pendingInvitations = injectPendingMutationVariables<InvitationChange>(memberInvitationMutationKey);
  protected readonly invitationRows = computed(() => invitationRows(
    this.invitations.data() ?? [], this.roles.data() ?? [], this.areas(), this.pendingInvitations(),
  ));
  protected readonly invitationState = computed(() => asyncState(this.invitations, this.invitations.data()?.length === 0));
  protected readonly creatingInvite = computed(() => isPendingFor(this.pendingInvitations(), change => change.kind === 'create'));
  protected readonly inviteErrors = signal<ReadonlyMap<string, string>>(new Map());
  protected readonly inviteLink = signal<string | null>(null);
  private readonly grantMutation = injectMemberGrantMutation();
  private readonly pendingGrants = injectPendingMutationVariables<GrantChange>(memberGrantMutationKey);
  private readonly roleMutation = injectMemberRoleMutation();
  private readonly revokeMutation = injectRevokeMemberMutation();

  private readonly pendingRoles = injectPendingMutationVariables<MemberRoleVars>(memberRoleMutationKey);
  private readonly pendingRevokes = injectPendingMutationVariables<RevokeMemberVars>(revokeMemberMutationKey);

  /** The user ids a membership change is in flight for — each row's controls disable on their own id. */
  protected readonly pendingUserIds = computed(() => pendingMemberIds(this.pendingRoles(), this.pendingRevokes(), this.pendingGrants()));

  /** The list's rows: each shows the role an in-flight change gives until it settles. */
  protected readonly rows = computed(() => memberRows(
    this.membersQuery.data() ?? [], this.pendingRoles(), this.pendingGrants(), this.roles.data(), this.areas(),
  ));

  protected readonly currentUserId = computed(() => this.meQuery.data()?.user_id ?? null);

  /** The listing state, including a settled empty result. */
  protected readonly triadState = computed(() => asyncState(this.membersQuery, this.membersQuery.data()?.length === 0));

  /** The last refused change's own `detail`, or `null`. Starting either change clears the other's error, so the line
   * always speaks of the latest attempt. */
  protected readonly changeError = computed<string | null>(() =>
    memberChangeErrorText(this.roleMutation.error() ?? this.revokeMutation.error() ?? this.grantMutation.error()),
  );

  /** The member a revocation is waiting on confirmation for. */
  protected readonly revoking = signal<Member | null>(null);

  protected readonly revokeConfirm = computed(() => revokePrompt(this.revoking()));
  protected readonly work = injectMemberWorkQuery(() => this.revoking()?.userId ?? null);
  protected readonly recipients = computed(() => handoverChoices(this.rows(), this.revoking()));

  protected onGrant(change: GrantChange): void {
    this.roleMutation.reset();
    this.revokeMutation.reset();
    this.grantMutation.mutate(change);
  }

  protected async onInvitation(change: InvitationChange): Promise<void> {
    const key = invitationKey(change);
    this.inviteErrors.update(errors => {
      const next = new Map(errors);
      next.delete(key);
      return next;
    });
    // Per-call observer callbacks detach on the next mutation. Each request must keep its own outcome.
    try {
      const token = await this.inviteMutation.mutateAsync(change);
      if (token) this.inviteLink.set(invitationLink(this.meQuery.data()?.public_url, token));
    } catch (error) {
      const message = memberChangeErrorText(error);
      if (message) this.inviteErrors.update(errors => new Map(errors).set(key, message));
    }
  }

  protected onChangeRole(vars: { userId: string; role: MemberRole }): void {
    this.revokeMutation.reset();
    this.roleMutation.mutate(vars);
  }

  protected onRevoke(member: Member): void {
    this.revoking.set(member);
  }

  protected onRevokeConfirmed(handTo: string): void {
    const member = this.revoking();
    this.revoking.set(null);
    if (member === null) return;
    this.roleMutation.reset();
    this.grantMutation.reset();
    this.revokeMutation.mutate({ userId: member.userId, handTo });
  }

  protected onRevokeCancelled(): void {
    this.revoking.set(null);
  }
}

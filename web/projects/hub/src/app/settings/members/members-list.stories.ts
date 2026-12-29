import type { Meta, StoryObj } from '@storybook/angular-vite';
import type { Member } from './members.domain';
import { member } from './members.builders';
import { fn } from 'storybook/test';
import { MembersList } from './members-list';
import { memberRows } from './members-page.model';

const meta: Meta<MembersList> = {
  title: 'Hub settings/Members list',
  component: MembersList,
  args: {
    state: 'ready',
    members: memberRows([member({ username: 'grace', displayName: 'Grace', role: 'guest', assignableRoles: ['guest', 'contributor'], revocable: true })], []),
    currentUserId: 'usr_self',
    changeRole: fn(),
    revoke: fn(),
  },
};
export default meta;
type Story = StoryObj<MembersList>;
export const Ready: Story = {};
export const Grants: Story = {
  args: {
    projectAccess: true,
    areas: [{ value: 'tenant', label: 'Whole tenant' }, { value: 'pr_w', label: 'winter' }],
    roles: [{ value: 'r_guest', label: 'guest' }, { value: 'r_contributor', label: 'contributor' }],
    members: memberRows([
      member({ userId: 'usr_self', grants: [
        { area: 'tenant', areaName: 'Whole tenant', roleId: 'r_admin', roleName: 'admin', assignableRoleIds: [], revocable: false },
      ] }),
      member({ userId: 'usr_grace', username: 'grace', displayName: 'Grace', removable: true, grants: [
        { area: 'pr_w', areaName: 'winter', roleId: 'r_guest', roleName: 'guest', assignableRoleIds: ['r_contributor'], revocable: true },
      ] }),
      member({ userId: 'usr_lin', username: 'lin', displayName: 'Lin' }),
    ], []),
    grant: fn(),
  },
};
export const GrantsPhone: Story = { ...Grants, globals: { viewport: { value: 'phone-sm', isRotated: false } } };
const GUEST: Partial<Member> = { role: 'guest', assignableRoles: ['guest', 'contributor'], revocable: true };

/** Several rows: a static self row, an actionable row, and a row whose change is in flight (its controls disabled). */
export const PendingRow: Story = {
  args: {
    members: memberRows([
      member({ userId: 'usr_self', username: 'ada', displayName: 'Ada', role: 'admin', assignableRoles: [], revocable: false }),
      member({ userId: 'usr_grace', username: 'grace', displayName: 'Grace', ...GUEST }),
      member({ userId: 'usr_otto', username: 'otto', displayName: 'Otto', ...GUEST }),
    ], []),
    pendingUserIds: ['usr_otto'],
  },
};

/** A list with no actions: the actor's own row and a row whose role they cannot change — no select, no revoke. */
export const NoActions: Story = {
  args: {
    members: memberRows([
      member({ userId: 'usr_self', username: 'ada', displayName: 'Ada', role: 'admin', assignableRoles: [], revocable: false }),
      member({ userId: 'usr_last', username: 'lin', displayName: 'Lin', role: 'admin', assignableRoles: ['admin'], revocable: false }),
    ], []),
  },
};
export const Loading: Story = { args: { state: 'loading' } };
export const Error: Story = { args: { state: 'error' } };
export const Empty: Story = { args: { state: 'empty', members: [] } };
export const PhoneSmall: Story = { globals: { viewport: { value: 'phone-sm', isRotated: false } } };

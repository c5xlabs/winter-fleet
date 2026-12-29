import type { Meta, StoryObj } from '@storybook/angular-vite';
import { fn } from 'storybook/test';
import { MemberInvitations } from './member-invitations';

const meta: Meta<MemberInvitations> = {
  title: 'Hub settings/Member invitations',
  component: MemberInvitations,
  args: {
    state: 'ready',
    invitations: [{ id: 'inv_1', pending: false, email: 'lin@example.org', roleId: 'r_guest', roleName: 'guest', areaName: 'winter' }],
    areas: [{ value: 'tenant', label: 'Whole tenant' }, { value: 'pr_w', label: 'winter' }],
    roles: [{ value: 'r_guest', label: 'guest' }, { value: 'r_contributor', label: 'contributor' }],
    changeInvitation: fn(),
    dismissLink: fn(),
  },
};
export default meta;
type Story = StoryObj<MemberInvitations>;
export const Ready: Story = {};
export const Loading: Story = { args: { state: 'loading' } };
export const Empty: Story = { args: { state: 'empty', invitations: [] } };
export const Error: Story = { args: { state: 'error' } };
export const Created: Story = { args: { link: 'https://hub.example.org/invite/example' } };
export const PhoneSmall: Story = { globals: { viewport: { value: 'phone-sm', isRotated: false } } };

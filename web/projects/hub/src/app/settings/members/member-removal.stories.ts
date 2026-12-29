import type { Meta, StoryObj } from '@storybook/angular-vite';
import { fn } from 'storybook/test';
import { MemberRemoval } from './member-removal';
import { member } from './members.builders';
import { revokePrompt } from './members-page.model';

const meta: Meta<MemberRemoval> = {
  title: 'Hub settings/Member removal',
  component: MemberRemoval,
  args: {
    prompt: revokePrompt(member())!,
    recipients: [{ value: '', label: 'Leave it waiting' }, { value: 'usr_lin', label: 'lin' }],
    work: { chunks: 5, cadences: 2 },
    confirmed: fn(),
    cancelled: fn(),
  },
};
export default meta;
type Story = StoryObj<MemberRemoval>;
export const Ready: Story = {};
export const Loading: Story = { args: { work: undefined } };
export const Error: Story = { args: { failed: true, work: undefined } };
export const PhoneSmall: Story = { globals: { viewport: { value: 'phone-sm', isRotated: false } } };

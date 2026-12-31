import { applicationConfig, type Meta, type StoryObj } from '@storybook/angular-vite';
import { provideTanStackQuery, QueryClient } from '@tanstack/angular-query-experimental';
import { provideFlags } from 'fleet/core';
import { HostVerbBar } from './host-verb-bar';
import { NO_HOST_VERBS } from './host-verbs.model';

const agentAccess = (on: boolean) => applicationConfig({
  providers: [
    provideTanStackQuery(new QueryClient()),
    provideFlags({ queryKey: ['flags'], queryFn: async () => ({ flags: { 'agent-access': on }, overridden: [] }) }),
  ],
});

const meta: Meta<HostVerbBar> = {
  title: 'Hub fleet/Host verb bar',
  component: HostVerbBar,
  args: {
    hostId: 'hs_1',
    hostName: 'build-box',
    verbs: { ...NO_HOST_VERBS, canAdd: true, canRetire: true, enrolled: { hostId: 'hs_1', token: 'example-host-token' } },
  },
};
export default meta;
type Story = StoryObj<HostVerbBar>;
export const EnrolledWithTrustNotice: Story = { decorators: [agentAccess(true)] };
export const EnrolledWithAgentAccessOff: Story = { decorators: [agentAccess(false)] };
export const PhoneSmall: Story = {
  decorators: [agentAccess(true)],
  globals: { viewport: { value: 'phone-sm', isRotated: false } },
};

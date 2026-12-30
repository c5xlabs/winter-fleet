import { applicationConfig, type Meta, type StoryObj } from '@storybook/angular-vite';
import { provideTanStackQuery, QueryClient } from '@tanstack/angular-query-experimental';
import { provideFlags } from 'fleet/core';
import { RunAs } from './run-as';

const meta: Meta<RunAs> = {
  title: 'Hub/Run as',
  component: RunAs,
  decorators: [applicationConfig({
    providers: [
      provideTanStackQuery(new QueryClient()),
      provideFlags({ queryKey: ['flags'], queryFn: async () => ({ flags: { 'agent-access': true }, overridden: [] }) }),
    ],
  })],
};
export default meta;

export const ReadOnly: StoryObj<RunAs> = {
  args: {
    projectId: 'project',
    graph: 'build',
    editable: false,
    current: { kind: 'identity', identity: { identity_id: 'id_release', name: 'Release manager' } },
  },
};

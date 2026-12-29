import { provideRouter, withDisabledInitialNavigation } from '@angular/router';
import { applicationConfig, type Meta, type StoryObj } from '@storybook/angular-vite';
import { eventLogEntry } from './event-log.builders';
import { EventsView } from './events-view';

const agents = { value: 'agents', label: 'Agents' };
const identity = { value: 'identity:aid_1', label: 'Reviewer' };
const act = { agent: 'Scout', identity: null, person: 'Alex', action: 'chunk.pause', subject: 'Review release notes' };
const row = eventLogEntry({ kind: 'act', runnerId: null, chunkId: 'ch_01KXKVVF1J3D6H6VYZ3XYN3YAB', act });

const meta: Meta<EventsView> = {
  title: 'Hub board/Events',
  component: EventsView,
  decorators: [applicationConfig({ providers: [provideRouter([], withDisabledInitialNavigation())] })],
  args: { state: 'ready', showRunnerFilter: true },
};
export default meta;
type Story = StoryObj<EventsView>;

export const WithIdentity: Story = {
  args: {
    actors: [agents, identity], actor: identity.value,
    events: [{ ...row, act: { ...act, identity: identity.label } }],
  },
};
export const WithoutIdentity: Story = {
  args: { actors: [agents], actor: agents.value, events: [row] },
};
export const NoActors: Story = {
  args: { actors: [], events: [eventLogEntry()] },
};

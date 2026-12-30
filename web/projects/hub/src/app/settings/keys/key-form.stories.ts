import type { Meta, StoryObj } from '@storybook/angular-vite';
import { KeyForm } from './key-form';
import type { KeyChoices } from './keys.domain';

const choices: KeyChoices = {
  grants: [{ kind: 'person', roleId: 'reader', role: 'Reader', projectId: 'winter', area: 'Winter' }],
  identities: [{ kind: 'identity', identityId: 'builder', name: 'Builder' }],
  defaultDays: 30, longestDays: 90,
};
const meta: Meta<KeyForm> = { title: 'Hub settings/Key form', component: KeyForm, args: { choices } };
export default meta;
export const Create: StoryObj<KeyForm> = {};
export const Unavailable: StoryObj<KeyForm> = {
  args: { choices: { ...choices, grants: [], identities: [] } },
};
export const Replace: StoryObj<KeyForm> = {
  args: {
    replacing: {
      id: 'one', name: 'Deploy', hint: '1234', person: 'Sam', actsAs: choices.identities[0],
      state: 'live', createdAt: '2026-01-01T00:00:00Z', expiresAt: '2026-02-01T00:00:00Z', lastUsedAt: null,
    },
  },
};

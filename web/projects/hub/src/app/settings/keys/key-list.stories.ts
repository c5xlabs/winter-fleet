import type { Meta, StoryObj } from '@storybook/angular-vite';
import { KeyList } from './key-list';
import type { KeyView } from './keys.domain';

const key: KeyView = {
  id: 'one', name: 'Deploy', person: 'Sam', hint: '1234', state: 'live',
  actsAs: { kind: 'identity', identityId: 'builder', name: 'Builder' },
  createdAt: '2026-01-01T00:00:00Z', expiresAt: '2026-04-01T00:00:00Z', lastUsedAt: '2026-01-10T12:00:00Z',
};
const keys: KeyView[] = [
  key,
  {
    ...key, id: 'two', name: 'Reports', state: 'expiring-soon', lastUsedAt: null,
    actsAs: { kind: 'person', roleId: 'reader', role: 'Reader', projectId: 'winter', area: 'Winter' },
  },
  { ...key, id: 'three', name: 'Laptop', state: 'expired' },
  { ...key, id: 'four', name: 'Previous build', state: 'ended' },
];
const meta: Meta<KeyList> = { title: 'Hub settings/Key list', component: KeyList, args: { keys } };
export default meta;
export const Personal: StoryObj<KeyList> = {};
export const Tenant: StoryObj<KeyList> = { args: { tenant: true } };
export const Empty: StoryObj<KeyList> = { args: { keys: [] } };

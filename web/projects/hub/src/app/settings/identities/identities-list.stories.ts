import type { Meta, StoryObj } from '@storybook/angular-vite';
import { fn } from 'storybook/test';
import { IdentitiesList } from './identities-list';
import { identity } from './identities.builders';

const meta: Meta<IdentitiesList> = {
  title: 'Hub settings/Automation identities',
  component: IdentitiesList,
  args: {
    rows: [identity(), identity({ id: 'id_2', name: 'Nightly checks', users: ['Key: Nightly build'], revocable: false })],
    areas: [{ value: 'prj_1', label: 'Winter' }],
    roles: [{ value: 'r1', label: 'Contributor' }, { value: 'r2', label: 'Guest' }],
    save: fn(), remove: fn(),
  },
};
export default meta;
type Story = StoryObj<IdentitiesList>;
export const Ready: Story = {};
export const Editing: Story = { args: { drafts: [{ ...identity(), original: identity() }] } };
export const Empty: Story = { args: { rows: [] } };

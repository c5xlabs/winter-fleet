import type { Meta, StoryObj } from '@storybook/angular-vite';
import { componentWrapperDecorator } from '@storybook/angular-vite';
import { fn } from 'storybook/test';
import { RolesGrid } from './roles-grid';
import { manyRoles, verbs } from './roles.builders';

const meta: Meta<RolesGrid> = {
  title: 'Hub settings/Roles grid',
  component: RolesGrid,
  args: { roles: manyRoles(), verbs, manager: true, state: 'ready', changeRole: fn() },
};
export default meta;
type Story = StoryObj<RolesGrid>;

export const ManyRoles: Story = {};
export const LightSurface: Story = {
  decorators: [componentWrapperDecorator(story =>
    `<div style="color-scheme: light; background: Canvas; --surface-resting: Canvas; --c-name: CanvasText; --c-meta: CanvasText; --c-body: CanvasText">${story}</div>`,
  )],
};
export const Phone: Story = { globals: { viewport: { value: 'phone-sm', isRotated: false } } };
export const ProjectManager: Story = { args: { manager: false } };
export const Refused: Story = {
  args: { failures: [{
    key: 'move/role-1', message: 'Cannot move holders.', refusals: ['members: Ada · Winter — cannot change your own grant'],
  }] },
};
export const Loading: Story = { args: { state: 'loading' } };
export const Empty: Story = { args: { state: 'empty' } };
export const Failed: Story = { args: { state: 'error' } };

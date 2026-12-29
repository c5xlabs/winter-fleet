import type { Meta, StoryObj } from '@storybook/angular-vite';
import { GrantLabel } from './grant-label';

const meta: Meta<GrantLabel> = { title: 'Hub settings/Grant label', component: GrantLabel };
export default meta;
export const Project: StoryObj<GrantLabel> = { args: { role: 'contributor', area: 'winter' } };
export const Tenant: StoryObj<GrantLabel> = { args: { role: 'admin', area: 'Whole tenant' } };

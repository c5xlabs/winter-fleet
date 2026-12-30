import type { Routes } from '@angular/router';
import { flagGuard } from 'fleet/shell';
import { managerGuard, tenantManagerGuard } from './manager.guard';

const accessGuards = [flagGuard('project-access'), managerGuard];

/** The Settings group — each view a child of the shell's tab row, so a tab is a deep link; `''` lands on Account. */
export const SETTINGS_ROUTES: Routes = [
  {
    path: '',
    loadComponent: () => import('./settings-shell').then((m) => m.SettingsShell),
    children: [
      { path: '', redirectTo: 'account', pathMatch: 'full' },
      { path: 'account', loadComponent: () => import('./account/account-page').then((m) => m.AccountPage) },
      { path: 'hub', loadComponent: () => import('./hub-settings/hub-settings-page').then((m) => m.HubSettingsPage) },
      { path: 'members', loadComponent: () => import('./members/members-page').then((m) => m.MembersPage) },
      {
        path: 'keys', canActivate: [flagGuard('access-keys'), tenantManagerGuard],
        loadComponent: () => import('./keys/keys.page').then((m) => m.KeysPage),
      },
      {
        path: 'roles', canActivate: accessGuards,
        loadComponent: () => import('./roles/roles.page').then((m) => m.RolesPage),
      },
      {
        path: 'identities', canActivate: accessGuards,
        loadComponent: () => import('./identities/identities.page').then((m) => m.IdentitiesPage),
      },
    ],
  },
];

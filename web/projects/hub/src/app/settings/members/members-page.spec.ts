import { memberWire } from './members-fixture.translate';
import { member } from './members.builders';
import { provideZonelessChangeDetection } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { QueryClient, provideTanStackQuery } from '@tanstack/angular-query-experimental';
import type { Member } from './members.domain';
import { OPERATOR_ME_RESPONSE, projectView, type RequestClientStub, settle, stubError, stubHubClient } from 'fleet/testing';

import { MembersPage } from './members-page';
import { provideFlags } from 'fleet/core';
import { hubMembersKey } from '../../core/query-keys';

const ACME = { tenant_id: 'ten_acme', name: 'Acme', role: 'admin' as const, permissions: ['user:manage' as const] };

const ME_ADMIN = {
  ...OPERATOR_ME_RESPONSE,
  user_id: 'usr_admin',
  username: 'ada',
  display_name: 'Ada',
  role: 'admin' as const,
  permissions: ['user:manage' as const],
  hub_admin: false,
  tenants: [ACME],
};

const MEMBERS: Member[] = [
  member({
    userId: 'usr_admin',
    username: 'ada',
    canHandTo: true,
    displayName: 'Ada',
    email: 'ada@example.com',
    role: 'admin',
    hubAdmin: false,
    createdAt: '2026-07-21T00:00:00Z',
    identities: [],
    assignableRoles: [],
    revocable: false,
  }),
  member({
    userId: 'usr_guest',
    username: 'grace',
    displayName: 'Grace',
    email: null,
    role: 'guest',
    hubAdmin: false,
    createdAt: '2026-07-21T00:00:00Z',
    identities: [],
    assignableRoles: ['guest', 'contributor', 'admin'],
    revocable: true,
  }),
];

type Routes = Parameters<typeof stubHubClient>[0];
type MembersAnswer = NonNullable<Routes['GET /api/members']>;

describe('MembersPage', () => {
  let stub: RequestClientStub;
  afterEach(() => {
    stub?.restore();
    sessionStorage.clear();
    document.querySelectorAll('dialog').forEach((d) => d.remove());
  });

  async function mount(me: typeof ME_ADMIN, members: MembersAnswer, routes: Routes = {}, projectAccess = false) {
    stub = stubHubClient({
      'GET /api/me': () => me,
      'GET /api/members': members,
      'GET /api/members/{user_id}/work': () => ({ chunks: 3, cadences: 2, sentinels: 0 }),
      'GET /api/invitations': () => ({ invitations: [] }),
      'GET /api/roles/projects': () => [projectView({ project_id: 'pr_w', slug: 'winter' }), projectView()],
      'GET /api/roles': () => ['guest', 'contributor', 'admin'].map(name => ({
        role_id: `r_${name}`, name, builtin: name, revision: 1, verbs: [], editable: [], holders: null,
      })),
      'PUT /api/members/{user_id}': (_request, { user_id }) => memberWire({ ...MEMBERS[1], userId: user_id }),
      'DELETE /api/members/{user_id}': () => undefined,
      ...routes,
    });
    await TestBed.configureTestingModule({
      imports: [MembersPage],
      providers: [
        provideZonelessChangeDetection(),
        provideFlags({ queryKey: ['flags'], queryFn: async () => ({ flags: { 'project-access': projectAccess }, overridden: [] }) }),
        provideTanStackQuery(new QueryClient({ defaultOptions: { queries: { retry: false } } })),
      ],
    }).compileComponents();
    const fixture = TestBed.createComponent(MembersPage);
    await settle(fixture);
    return { fixture, el: fixture.nativeElement as HTMLElement };
  }

  async function choose(fixture: { whenStable(): Promise<unknown> }, el: HTMLElement, userId: string, role: string) {
    el.querySelector<HTMLElement>(`[data-user-id="${userId}"] [data-testid="members-list-role-select"]`)!.click();
    await fixture.whenStable();
    document.querySelector<HTMLElement>(`[role="listbox"] [role="option"][title="${role}"]`)!.click();
  }

  async function pick(fixture: { whenStable(): Promise<unknown> }, id: string, title: string) {
    document.querySelector<HTMLElement>(`[data-testid="${id}"]`)!.click();
    await fixture.whenStable();
    document.querySelector<HTMLElement>(`[role="option"][title="${title}"]`)!.click();
    await fixture.whenStable();
  }

  const granted = member({
    ...MEMBERS[1], removable: false,
    grants: [
      { area: 'pr_w', areaName: 'winter', roleId: 'r_guest', roleName: 'guest', assignableRoleIds: ['r_contributor'], revocable: true },
      { area: 'tenant', areaName: 'Whole tenant', roleId: 'r_admin', roleName: 'admin', assignableRoleIds: [], revocable: false },
    ],
  });

  it('uses only legacy controls and reads when project access is off', async () => {
    const { el } = await mount(ME_ADMIN, () => [memberWire(granted)]);
    expect(el.querySelector('[data-testid="members-list-role-select"]')).toBeTruthy();
    expect(el.querySelector('[data-testid="members-list-revoke"]')).toBeTruthy();
    expect(el.querySelector('[data-testid="members-add-form"], [data-testid="members-grant"]')).toBeNull();
    expect(stub.forRoute('/api/roles')).toHaveLength(0);
    expect(stub.forRoute('/api/roles/projects')).toHaveLength(0);
    expect(stub.forRoute('/api/invitations')).toHaveLength(0);
  });

  it('offers exactly the allowed grant changes independently of membership removal', async () => {
    const { fixture, el } = await mount(ME_ADMIN, () => [memberWire(granted)], {
      'PUT /api/members/{user_id}/grants/{area}': () => memberWire(granted),
      'DELETE /api/members/{user_id}/grants/{area}': () => undefined,
    }, true);
    expect(el.querySelector('[data-testid="members-list-role-select"], [data-testid="members-list-revoke"]')).toBeNull();
    expect(el.querySelectorAll('app-grant-label')).toHaveLength(2);
    expect(el.querySelector('[data-area="tenant"] button')).toBeNull();
    expect(el.querySelector('[data-area="pr_w"]')?.textContent).toContain('winter');
    el.querySelector<HTMLElement>('[data-testid="members-grant-role"]')!.click();
    await fixture.whenStable();
    expect(document.querySelector('[role="option"][title="admin"]')).toBeNull();
    document.querySelector<HTMLElement>('[role="option"][title="contributor"]')!.click();
    await settle(fixture);
    expect(stub.forRoute('/api/members/usr_guest/grants/pr_w', 'PUT')[0].body).toEqual({ role_id: 'r_contributor' });
    el.querySelector<HTMLElement>('[data-testid="members-revoke-grant"]')!.click();
    await settle(fixture);
    expect(stub.forRoute('/api/members/usr_guest/grants/pr_w', 'DELETE')).toHaveLength(1);
    expect(stub.forRoute('/api/members', 'GET')).toHaveLength(3);
  });

  it('adds a grant by exact username even when a project manager sees no members', async () => {
    const me = { ...ME_ADMIN, reach: { tenant: [], projects: { pr_w: ['user:manage' as const] } } };
    const { fixture, el } = await mount(me, () => [], {
      'PUT /api/members/{user_id}/grants/{area}': () => memberWire(granted),
    }, true);
    const input = el.querySelector<HTMLInputElement>('[data-testid="members-username"]')!;
    expect(stub.forRoute('/api/invitations')).toHaveLength(0);
    input.value = ' grace ';
    input.dispatchEvent(new Event('input'));
    el.querySelector<HTMLElement>('[data-testid="members-area"]')!.click();
    await fixture.whenStable();
    expect(document.querySelectorAll('[role="option"]')).toHaveLength(1);
    document.querySelector<HTMLElement>('[role="option"][title="winter"]')!.click();
    await pick(fixture, 'members-role', 'contributor');
    el.querySelector<HTMLElement>('[data-testid="members-save-grant"]')!.click();
    await settle(fixture);
    expect(stub.forRoute('/api/members/grace/grants/pr_w', 'PUT')[0].body).toEqual({ role_id: 'r_contributor' });
  });

  it('adds only a missing area from a member card and refreshes the grant label', async () => {
    let changed = false;
    const { fixture, el } = await mount(ME_ADMIN, () => [memberWire(changed ? granted : {
      ...granted, grants: granted.grants.slice(1),
    })], {
      'PUT /api/members/{user_id}/grants/{area}': () => {
        changed = true;
        return memberWire(granted);
      },
    }, true);
    el.querySelector<HTMLElement>('[data-testid="members-add-grant"]')!.click();
    await fixture.whenStable();
    el.querySelector<HTMLElement>('[data-testid="members-area"]')!.click();
    await fixture.whenStable();
    expect(document.querySelector('[role="option"][title="Whole tenant"]')).toBeNull();
    document.querySelector<HTMLElement>('[role="option"][title="winter"]')!.click();
    await pick(fixture, 'members-role', 'guest');
    el.querySelector<HTMLElement>('[data-testid="members-save-grant"]')!.click();
    await settle(fixture);
    expect(stub.forRoute('/api/members/usr_guest/grants/pr_w', 'PUT')[0].body).toEqual({ role_id: 'r_guest' });
    expect(el.querySelector('[data-area="pr_w"] app-grant-label')?.textContent).toContain('guest · winter');
  });

  it('keeps invitation edits independent of creation and reports a late refusal on its own row', async () => {
    const invitation = {
      invitation_id: 'inv_1', email: 'lin@example.org', role: 'guest' as const, role_id: 'r_guest', project_id: 'pr_w',
      created_at: '2026-12-01T00:00:00Z', expires_at: '2026-12-08T00:00:00Z', created_by: 'usr_admin',
      state: 'live' as const, accepted_by: null,
    };
    let release!: () => void;
    const held = new Promise<void>(resolve => { release = resolve; });
    const { fixture, el } = await mount(ME_ADMIN, () => [], {
      'GET /api/invitations': () => ({ invitations: [invitation, { ...invitation, invitation_id: 'inv_2', email: 'grace@example.org' }] }),
      'POST /api/invitations': async () => {
        await held;
        return { invitation: { ...invitation, invitation_id: 'inv_3' }, token: 'only-once' };
      },
      'PATCH /api/invitations/{invitation_id}': async (_request, { invitation_id }) => {
        if (invitation_id === 'inv_1') {
          await held;
          return stubError(409, { detail: 'Lin already accepted' });
        }
        return { ...invitation, invitation_id };
      },
    }, true);
    const input = el.querySelector<HTMLInputElement>('[data-testid="members-invite-email"]')!;
    input.value = 'new@example.org';
    input.dispatchEvent(new Event('input'));
    await pick(fixture, 'members-invite-area', 'winter');
    await pick(fixture, 'members-invite-role', 'guest');
    const create = el.querySelector<HTMLButtonElement>('[data-testid="members-invite"]')!;
    create.click();
    await vi.waitFor(() => expect(create.disabled).toBe(true));
    const [lin, grace] = el.querySelectorAll<HTMLButtonElement>('[data-testid="members-invitation-role"]');
    expect(lin.disabled).toBe(false);
    // A held request keeps the fixture unstable. Wait on the individual controls instead.
    const chooseRole = async (button: HTMLButtonElement, title: string) => {
      button.click();
      const option = await vi.waitFor(() => {
        const item = document.querySelector<HTMLElement>(`[role="option"][title="${title}"]`);
        expect(item).toBeTruthy();
        return item!;
      });
      option.click();
    };
    await chooseRole(lin, 'contributor');
    await vi.waitFor(() => expect(lin.disabled).toBe(true));
    expect(grace.disabled).toBe(false);
    await chooseRole(grace, 'admin');
    await vi.waitFor(() => expect(stub.forRoute('/api/invitations/inv_2', 'PATCH')).toHaveLength(1));
    await vi.waitFor(() => expect(grace.disabled).toBe(false));
    expect(lin.disabled).toBe(true);
    expect(create.disabled).toBe(true);
    release();
    await settle(fixture);
    expect(el.querySelector('[data-testid="members-invite-link"]')?.textContent).toContain('/invite/only-once');
    expect(el.querySelector('[data-invitation-id="inv_1"]')?.textContent).toContain('Lin already accepted');
    expect(el.querySelector('[data-invitation-id="inv_2"]')?.textContent).not.toContain('Lin already accepted');
  });

  it('invites to one project, shows the one-time link and changes only a live invitation’s role', async () => {
    const invitation = {
      invitation_id: 'inv_1', email: 'lin@example.org', role: 'guest' as const, role_id: 'r_guest', project_id: 'pr_w',
      created_at: '2026-12-01T00:00:00Z', expires_at: '2026-12-08T00:00:00Z', created_by: 'usr_admin',
      state: 'live' as const, accepted_by: null,
    };
    let created = false;
    const { fixture, el } = await mount({ ...ME_ADMIN, public_url: 'https://hub.example.org' }, () => [], {
      'GET /api/invitations': () => ({ invitations: [
        { ...invitation, invitation_id: 'inv_old', state: 'expired' as const },
        ...(created ? [invitation] : []),
      ] }),
      'POST /api/invitations': () => {
        created = true;
        return { invitation, token: 'once' };
      },
      'PATCH /api/invitations/{invitation_id}': () => {
        invitation.role_id = 'r_contributor';
        return invitation;
      },
    }, true);
    const input = el.querySelector<HTMLInputElement>('[data-testid="members-invite-email"]')!;
    input.value = invitation.email;
    input.dispatchEvent(new Event('input'));
    await pick(fixture, 'members-invite-area', 'winter');
    await pick(fixture, 'members-invite-role', 'guest');
    el.querySelector<HTMLElement>('[data-testid="members-invite"]')!.click();
    await settle(fixture);
    expect(stub.forRoute('/api/invitations', 'POST')[0].body).toEqual({
      email: invitation.email, role_id: 'r_guest', project_id: 'pr_w',
    });
    expect(el.querySelector('[data-testid="members-invite-link"]')?.textContent).toBe('https://hub.example.org/invite/once');
    expect(el.querySelectorAll('[data-testid="members-invitation"]')).toHaveLength(1);
    await pick(fixture, 'members-invitation-role', 'contributor');
    await settle(fixture);
    expect(stub.forRoute('/api/invitations/inv_1', 'PATCH')[0].body).toEqual({ role_id: 'r_contributor' });
    expect(el.querySelector('[data-testid="members-invitation"] app-grant-label')?.textContent).toContain('contributor · winter');
  });

  it('counts sentinels among the unfinished work when there are any', async () => {
    const { fixture, el } = await mount(ME_ADMIN, () =>
      [MEMBERS[0], { ...granted, removable: true }].map(memberWire), {
        'GET /api/members/{user_id}/work': () => ({ chunks: 3, cadences: 2, sentinels: 1 }),
      }, true);
    el.querySelector<HTMLElement>('[data-testid="members-list-revoke"]')!.click();
    await settle(fixture);
    const work = document.querySelector('[data-testid="members-work"]')?.textContent?.replace(/\s+/g, ' ');
    expect(work).toContain('3 chunks, 2 cadences, 1 sentinel.');
  });

  it('offers a handover for a removable member even if legacy revocation is false', async () => {
    const { fixture, el } = await mount(ME_ADMIN, () =>
      [MEMBERS[0], { ...granted, revocable: false, removable: true }].map(memberWire), {}, true);
    el.querySelector<HTMLElement>('[data-testid="members-list-revoke"]')!.click();
    await settle(fixture);
    expect(document.querySelector('[data-testid="members-work"]')?.textContent).toContain('3 chunks, 2 cadences.');
    await pick(fixture, 'members-hand-to', 'ada');
    document.querySelector<HTMLElement>('[data-testid="members-page-revoke-confirm-confirm"]')!.click();
    await settle(fixture);
    expect(stub.forRoute('/api/members/usr_guest', 'DELETE')[0].search).toBe('?hand_to=usr_admin');
  });

  it('blocks removal when unfinished work cannot be read', async () => {
    const { fixture, el } = await mount(ME_ADMIN, () => MEMBERS.map(memberWire), {
      'GET /api/members/{user_id}/work': () => stubError(403, { detail: 'refused' }),
    });
    el.querySelector<HTMLElement>('[data-testid="members-list-revoke"]')!.click();
    await settle(fixture);
    expect(document.querySelector<HTMLButtonElement>('[data-testid="members-page-revoke-confirm-confirm"]')?.disabled).toBe(true);
    expect(document.body.textContent).toContain('Failed to load unfinished work');
  });

  it("lists the tenant's members from GET /api/members, never the users route", async () => {
    const { el } = await mount(ME_ADMIN, () => MEMBERS.map(memberWire));

    expect(el.querySelectorAll('[data-testid="members-list-row"]')).toHaveLength(2);
    expect(stub.forRoute('/api/members', 'GET')).toHaveLength(1);
    expect(stub.forRoute('/api/users', 'GET')).toHaveLength(0);
  });

  it('labels the list Members', async () => {
    const { el } = await mount(ME_ADMIN, () => MEMBERS.map(memberWire));

    expect(el.querySelector('[data-testid="members-list"]')?.getAttribute('aria-label')).toBe('Members');
  });

  it('keeps the labeled panel for an empty listing', async () => {
    const { el } = await mount(ME_ADMIN, () => []);

    const panel = el.querySelector('[data-testid="members-list"]');
    expect(panel?.getAttribute('aria-label')).toBe('Members');
    expect(panel?.querySelector('[data-testid="members-list-empty"]')).toBeTruthy();
  });

  it('keeps a refused change visible when the listing becomes empty', async () => {
    const { fixture, el } = await mount(ME_ADMIN, () => MEMBERS.map(memberWire), {
      'PUT /api/members/{user_id}': () => stubError(409, { detail: 'refused' }),
    });
    await choose(fixture, el, 'usr_guest', 'contributor');
    await settle(fixture);
    TestBed.inject(QueryClient).setQueryData(hubMembersKey, []);
    await settle(fixture);

    expect(el.querySelector('[data-testid="members-list-empty"]')).toBeTruthy();
    expect(el.querySelector('[data-testid="members-page-change-error"]')?.textContent).toContain('refused');
  });

  it('keeps a pending confirmation when the listing becomes empty', async () => {
    const { fixture, el } = await mount(ME_ADMIN, () => MEMBERS.map(memberWire));
    el.querySelector<HTMLElement>('[data-user-id="usr_guest"] [data-testid="members-list-revoke"]')!.click();
    await settle(fixture);
    TestBed.inject(QueryClient).setQueryData(hubMembersKey, []);
    await settle(fixture);

    expect(el.querySelector('[data-testid="members-list-empty"]')).toBeTruthy();
    expect(document.querySelector('[data-testid="members-page-revoke-confirm"]')).toBeTruthy();
  });

  it('renders an error state when the listing is refused (403, below user:manage)', async () => {
    const { el } = await mount(ME_ADMIN, () => stubError(403, { detail: "missing permission 'user:manage'" }));

    expect(el.querySelector('[data-testid="members-list"] [data-testid="members-page-error"]')).toBeTruthy();
  });

  it("keeps the actor's own row read-only", async () => {
    const { el } = await mount(ME_ADMIN, () => MEMBERS.map(memberWire));

    const own = el.querySelector('[data-user-id="usr_admin"]');
    expect(own?.querySelector('[data-testid="members-list-username"]')?.textContent).toContain('(you)');
    expect(own?.querySelector('[data-testid="members-list-revoke"]')).toBeNull();
  });

  it('changes a role with PUT /api/members/{id}', async () => {
    const { fixture, el } = await mount(ME_ADMIN, () => MEMBERS.map(memberWire), {
      'PUT /api/members/{user_id}': () => memberWire({ ...MEMBERS[1], role: 'contributor' }),
    });

    await choose(fixture, el, 'usr_guest', 'contributor');
    await settle(fixture);

    const puts = stub.forRoute('/api/members/usr_guest', 'PUT');
    expect(puts).toHaveLength(1);
    expect(puts[0].body).toEqual({ role: 'contributor' });
    expect(stub.forRoute('/api/users/usr_guest/role', 'POST')).toHaveLength(0);
  });

  it('renders the refreshed server listing after a role change', async () => {
    let changed = false;
    const { fixture, el } = await mount(ME_ADMIN, () =>
      [MEMBERS[0], member({ ...MEMBERS[1], role: changed ? 'contributor' : 'guest' })].map(memberWire), {
      'PUT /api/members/{user_id}': () => {
        changed = true;
        return memberWire({ ...MEMBERS[1], role: 'contributor' });
      },
    });
    await choose(fixture, el, 'usr_guest', 'contributor');
    await settle(fixture);
    expect(stub.forRoute('/api/members', 'GET')).toHaveLength(2);
    expect(el.querySelector('[data-user-id="usr_guest"] [data-testid="members-list-role-select"]')?.getAttribute('aria-label'))
      .toContain('contributor');
  });

  it('surfaces a refused role change instead of appearing to succeed', async () => {
    const { fixture, el } = await mount(ME_ADMIN, () => MEMBERS.map(memberWire), {
      'PUT /api/members/{user_id}': () => stubError(409, { detail: 'a tenant keeps at least one admin' }),
    });

    await choose(fixture, el, 'usr_guest', 'contributor');
    await settle(fixture);

    expect(el.querySelector('[data-testid="members-page-change-error"]')?.textContent).toContain(
      'a tenant keeps at least one admin',
    );
  });

  it('shows the picked role while the save is in flight, and the previous one after a refusal', async () => {
    let refuse!: () => void;
    const held = new Promise<void>((resolve) => (refuse = resolve));
    const { fixture, el } = await mount(ME_ADMIN, () => MEMBERS.map(memberWire), {
      'PUT /api/members/{user_id}': async () => {
        await held;
        return stubError(409, { detail: 'refused' });
      },
    });
    const select = () => el.querySelector<HTMLElement>('[data-user-id="usr_guest"] [data-testid="members-list-role-select"]')!;

    await choose(fixture, el, 'usr_guest', 'contributor');
    await vi.waitFor(() => expect(select().hasAttribute('disabled')).toBe(true));
    expect(select().textContent).toContain('contributor');
    expect(select().closest('fleet-kit-select')?.getAttribute('title')).toBe('contributor');

    refuse();
    await settle(fixture);
    await vi.waitFor(() => expect(select().textContent).toContain('guest'));
    expect(select().closest('fleet-kit-select')?.getAttribute('title')).toBe('guest');
  });

  it('revokes with DELETE /api/members/{id} only once confirmed', async () => {
    const { fixture, el } = await mount(ME_ADMIN, () => MEMBERS.map(memberWire));

    el.querySelector<HTMLElement>('[data-user-id="usr_guest"] [data-testid="members-list-revoke"]')!.click();
    await settle(fixture);
    expect(stub.forRoute('/api/members/usr_guest', 'DELETE')).toHaveLength(0);
    expect(document.querySelector('[data-testid="members-page-revoke-confirm"]')?.textContent).toContain('Grace (grace)');
    expect(document.querySelector('[data-testid="members-page-revoke-confirm"]')?.textContent).toContain('this tenant');
    expect(document.querySelector('[data-testid="members-hand-to"]')?.textContent).toContain('Leave it waiting');

    document.querySelector<HTMLElement>('[data-testid="members-page-revoke-confirm-confirm"]')!.click();
    await settle(fixture);

    expect(stub.forRoute('/api/members/usr_guest', 'DELETE')).toHaveLength(1);
    expect(stub.forRoute('/api/members/usr_guest', 'DELETE')[0].search).toBe('');
    expect(document.querySelector('[data-testid="members-page-revoke-confirm"]')).toBeNull();
  });

  it('cancelling the confirmation revokes nothing', async () => {
    const { fixture, el } = await mount(ME_ADMIN, () => MEMBERS.map(memberWire));

    el.querySelector<HTMLElement>('[data-user-id="usr_guest"] [data-testid="members-list-revoke"]')!.click();
    await settle(fixture);
    document.querySelector<HTMLElement>('[data-testid="members-page-revoke-confirm-cancel"]')!.click();
    await settle(fixture);

    expect(stub.forRoute('/api/members/usr_guest', 'DELETE')).toHaveLength(0);
    expect(document.querySelector('[data-testid="members-page-revoke-confirm"]')).toBeNull();
  });

  it('surfaces a refused revocation', async () => {
    const { fixture, el } = await mount(ME_ADMIN, () => MEMBERS.map(memberWire), {
      'DELETE /api/members/{user_id}': () => stubError(409, { detail: 'a tenant keeps at least one admin' }),
    });

    el.querySelector<HTMLElement>('[data-user-id="usr_guest"] [data-testid="members-list-revoke"]')!.click();
    await settle(fixture);
    document.querySelector<HTMLElement>('[data-testid="members-page-revoke-confirm-confirm"]')!.click();
    await settle(fixture);

    expect(el.querySelector('[data-testid="members-page-change-error"]')?.textContent).toContain(
      'a tenant keeps at least one admin',
    );
  });
});

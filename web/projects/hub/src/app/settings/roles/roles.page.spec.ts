import { provideZonelessChangeDetection } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { QueryClient, provideTanStackQuery } from '@tanstack/angular-query-experimental';
import { OPERATOR_ME_RESPONSE, type RequestClientStub, settle, stubHubClient } from 'fleet/testing';
import { RolesPage } from './roles.page';
import { hubRolesKey } from '../../core/query-keys';
import { holderRefusals } from './roles.translate';

const role = {
  role_id: 'reviewer', name: 'Reviewer', builtin: null, revision: 7,
  verbs: ['fleet:view' as const], editable: ['fleet:view' as const],
  holders: {
    members: [{ id: 'ada', name: 'Ada', area: { kind: 'project' as const, name: 'Winter' } }],
    identities: [], keys: [], invitations: [],
  },
};

describe('RolesPage', () => {
  let stub: RequestClientStub;
  afterEach(() => stub?.restore());

  async function mount(manager: boolean) {
    const writes: RequestClientStub['requests'] = [];
    let revision = role.revision;
    stub = stubHubClient({
      'GET /api/me': () => ({
        ...OPERATOR_ME_RESPONSE,
        reach: { tenant: manager ? ['user:manage', 'fleet:view'] : [], projects: { winter: ['user:manage'] } },
      }),
      'GET /api/roles': () => [{ ...role, role_id: 'admin', builtin: 'admin', name: 'admin' }, { ...role, revision }],
      'GET /api/verbs': () => [
        { verb: 'fleet:view', held_in: 'project', help: 'See work.' },
        { verb: 'runner:add', held_in: 'tenant', help: 'Add a runner.' },
      ],
      'PATCH /api/roles/{role_id}': request => {
        writes.push(request);
        return role;
      },
    });
    TestBed.configureTestingModule({
      imports: [RolesPage],
      providers: [provideZonelessChangeDetection(), provideTanStackQuery(new QueryClient())],
    });
    const fixture = TestBed.createComponent(RolesPage);
    await settle(fixture);
    const root = fixture.nativeElement as HTMLElement;
    const cells = [...root.querySelectorAll<HTMLInputElement>('td input')];
    return { root, cells, writes, fixture, advance: () => revision++ };
  }

  it('locks admin and unlisted cells and sends only the edited verb with its revision', async () => {
    const { cells, writes, fixture } = await mount(true);
    expect(cells.map(cell => cell.disabled)).toEqual([true, false, true, true]);
    cells[1].click();
    await settle(fixture);
    expect(writes).toHaveLength(1);
    expect(writes[0].headers['if-match']).toBe('7');
    expect(writes[0].body).toEqual({ remove: ['fleet:view'] });
  });

  it('offers no writes to a project manager even with an editable cell in the response', async () => {
    const { root, cells } = await mount(false);
    expect(cells.map(cell => cell.disabled)).toEqual([true, true, true, true]);
    expect(root.querySelector('button')).toBeNull();
    expect(root.textContent).toContain('Add a runner.');
  });

  it('shows holders and keeps the rename revision captured before a refresh', async () => {
    const { root, fixture, writes, advance } = await mount(true);
    root.querySelector<HTMLButtonElement>('[aria-label="Details for Reviewer"]')!.click();
    await settle(fixture);
    expect(root.textContent).toContain('Ada · Winter');
    root.querySelector<HTMLButtonElement>('[data-testid="roles-rename"]')!.click();
    await settle(fixture);
    const input = root.querySelector<HTMLInputElement>('[data-testid="roles-name"]')!;
    input.value = 'Reader';
    input.dispatchEvent(new Event('input'));
    await settle(fixture);
    const client = TestBed.inject(QueryClient);
    advance();
    await client.invalidateQueries({ queryKey: hubRolesKey });
    await settle(fixture);
    root.querySelector<HTMLButtonElement>('[data-testid="roles-save"]')!.click();
    await settle(fixture);
    expect(writes[0].headers['if-match']).toBe('7');
    expect(writes[0].body).toEqual({ name: 'Reader' });
    expect(root.querySelector('[data-testid="roles-name"]')).toBeNull();
  });

  it('names each blocked holder and the reason for a refused move or removal', () => {
    expect(holderRefusals({ holders: [
      { kind: 'members', name: 'Ada', project_id: 'winter', reason: 'own grant' },
      { kind: 'keys', name: 'Build', project_id: null },
    ] })).toEqual(['members: Ada · winter — own grant', 'keys: Build · tenant — still holds this role']);
  });
});

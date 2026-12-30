import { Component, provideZonelessChangeDetection, signal } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { provideRouter, Router, RouterOutlet } from '@angular/router';
import { QueryClient, provideTanStackQuery } from '@tanstack/angular-query-experimental';
import { By } from '@angular/platform-browser';
import { RunAs } from '../../core/run-as/run-as';
import { provideFlags } from 'fleet/shell';
import { FLEET_CLOCK } from 'fleet/core';
import {
  operatorWithPermissions, OPERATOR_ME_RESPONSE,
  gardenCadenceErrandView,
  gardenCadenceView,
  gardenChoreView,
  gardenRoutineView,
  type RequestClientStub,
  settle,
  stubError,
  stubHubClient,
} from 'fleet/testing';

import { GardeningCadenceDetail } from './gardening-cadence-detail';
import { HUB_PROJECT_FILTER } from '../../core/project-filter';

@Component({ selector: 'app-test-cadence-detail-host', imports: [RouterOutlet], template: '<router-outlet />' })
class TestCadenceDetailHost {}

const EVENING = gardenCadenceView({
  slug: 'evening',
  revision: 7,
  chores: [gardenChoreView(), gardenChoreView({ chore_id: 'chr_2', key: 'odd', routine: 'docs', scopes: ['web'], promote: false })],
});

const MORNING = gardenCadenceView({ slug: 'morning', revision: 2, chores: EVENING.chores });

/** Render what has arrived without waiting for the app to be stable, for a save held open on purpose. */
async function pump(fixture: { detectChanges: () => void }): Promise<void> {
  for (let i = 0; i < 8; i += 1) {
    fixture.detectChanges();
    await new Promise((resolve) => setTimeout(resolve, 0));
  }
}

/** Exercises the cadence detail container: the slug resolved, its errands read, and every write's request. */
describe('GardeningCadenceDetail', () => {
  let stub: RequestClientStub;
  afterEach(() => stub?.restore());

  async function render(
    opts: { projectId?: string; runAsEditable?: boolean; url?: string; permissions?: typeof OPERATOR_ME_RESPONSE.permissions; patch?: () => unknown; errands?: () => unknown; cadences?: () => unknown[]; routineScopes?: () => unknown } = {},
  ) {
    stub = stubHubClient({
      'GET /api/graphs': () => [],
      'GET /api/run-as-choices': () => [{ kind: 'builder', identity: null }, { kind: 'person', identity: null }],
      'GET /api/me': () => (opts.permissions ? operatorWithPermissions(opts.permissions) : OPERATOR_ME_RESPONSE),
      'GET /api/projects/{project}/cadences': (opts.cadences ?? (() => [{ ...EVENING, project_id: opts.projectId ?? null }])) as never,
      'GET /api/cadences/{cadence_id}': () => ({
        ...EVENING,
        run_as_editable: opts.runAsEditable ?? true,
        accountable: { name: 'Riley', user_id: 'user_1' },
        awaiting_person: { person: { name: 'Riley', user_id: 'user_1' }, since: '2026-07-13T12:00:00Z' },
      }),
      'GET /api/cadences/{cadence_id}/errands': (opts.errands ?? (() => [
        gardenCadenceErrandView({ scope: 'blizzard' }),
        gardenCadenceErrandView({ chore: 'odd', scope: 'web', state: 'due' }),
      ])) as never,
      'PATCH /api/cadences/{cadence_id}': (opts.patch ?? (() => EVENING)) as never,
      'POST /api/cadences/{cadence_id}/retire': () => ({ ...EVENING, retired: true }),
      'POST /api/cadences/{cadence_id}/enable': () => EVENING,
      'GET /api/projects/{project}/routines': () => [
        gardenRoutineView({ project_id: opts.projectId ?? null, routine_id: 'rtn_docs', name: 'Docs', slug: 'docs' }),
        gardenRoutineView({ project_id: opts.projectId ?? null, routine_id: 'rtn_nightly', name: 'Nightly', slug: 'nightly', graph_name: 'review' }),
      ],
      'GET /api/routines/{routine_id}/scopes': (opts.routineScopes ?? (() => ['api', 'web'])) as never,
    });
    await TestBed.configureTestingModule({
      imports: [TestCadenceDetailHost],
      providers: [
        provideZonelessChangeDetection(),
        provideFlags({ queryKey: ['flags'], queryFn: async () => ({ flags: { 'agent-access': true }, overridden: [] }) }),
        provideTanStackQuery(new QueryClient({ defaultOptions: { queries: { retry: false } } })),
        provideRouter([
          { path: 'gardening/cadences', component: GardeningCadenceDetail },
          { path: 'gardening/cadences/:cadenceSlug', component: GardeningCadenceDetail },
        ]),
        { provide: HUB_PROJECT_FILTER, useValue: signal('acme').asReadonly() },
      ],
    }).compileComponents();
    const queryClient = TestBed.inject(QueryClient);
    const fixture = TestBed.createComponent(TestCadenceDetailHost);
    await TestBed.inject(Router).navigateByUrl(opts.url ?? '/gardening/cadences/evening');
    await settle(fixture, 12);
    const el = fixture.nativeElement as HTMLElement;
    const q = (testid: string) => el.querySelector<HTMLElement>(`[data-testid="${testid}"]`);
    const click = async (testid: string) => {
      q(testid)!.click();
      await settle(fixture, 12);
    };
    const type = async (testid: string, value: string) => {
      const input = q(testid) as HTMLInputElement;
      input.value = value;
      input.dispatchEvent(new Event('input', { bubbles: true }));
      await settle(fixture, 12);
    };
    return { fixture, el, q, click, type, queryClient };
  }

  /** A PATCH that refuses with a revision conflict once `release` is called. */
  function heldConflict() {
    let release!: () => void;
    const held = new Promise<void>((resolve) => (release = resolve));
    const patch = async () => {
      await held;
      return stubError(409, { type: 'urn:blizzard:problem:revision-conflict', detail: 'the cadence changed since it was read' });
    };
    return { patch, release };
  }

  const escape = (dialog: HTMLElement) => dialog.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }));

  it('rests on its own empty state with nothing selected', async () => {
    const { q } = await render({ url: '/gardening/cadences' });
    expect(q('gardening-cadence-panel-empty')).not.toBeNull();
    expect(stub.forRoute('/api/cadences/cad_evening/errands', 'GET')).toHaveLength(0);
  });

  it("resolves the slug and reads that cadence's errands by id", async () => {
    const { q } = await render();
    expect(q('gardening-cadence-panel')).not.toBeNull();
    expect(stub.forRoute('/api/cadences/cad_evening', 'GET')).toHaveLength(1);
    expect(q('gardening-cadence-panel')?.textContent).toContain('Accountable: Riley');
    expect(q('gardening-cadence-panel')?.textContent).toContain('Awaiting person: Riley');
    expect(stub.forRoute('/api/cadences/cad_evening/errands', 'GET')).toHaveLength(1);
    expect(q('gardening-cadence-errand-nightly-blizzard')).not.toBeNull();
    expect(q('gardening-cadence-errand-odd-web')?.textContent).toContain('due');
  });

  it.each(['rename', 'nightly', 'odd'])('blocks %s if the result still promotes without control', async (edit) => {
    const { click, type } = await render({ permissions: ['fleet:view', 'cadence:edit'] });
    if (edit === 'rename') {
      await click('gardening-cadence-panel-edit');
      await type('gardening-cadence-edit-name', 'Evening sweep');
      await click('gardening-cadence-edit-save');
    } else {
      await click(`gardening-cadence-chore-edit-${edit}`);
      await type(`gardening-chore-edit-${edit}-note`, 'New note');
      await click(`gardening-chore-edit-${edit}-save`);
    }
    expect(stub.forRoute('/api/cadences/cad_evening', 'PATCH')).toHaveLength(0);
  });

  it('allows clearing the last promotion but not removing a different chore', async () => {
    const { click, q } = await render({ permissions: ['fleet:view', 'cadence:edit'] });
    expect(q('gardening-cadence-chore-remove-odd')?.matches(':disabled')).toBe(true);
    expect(q('gardening-cadence-chore-remove-nightly')?.matches(':disabled')).toBe(false);
    await click('gardening-cadence-chore-edit-nightly');
    await click('gardening-chore-edit-nightly-promote');
    await click('gardening-chore-edit-nightly-save');
    expect(stub.forRoute('/api/cadences/cad_evening', 'PATCH')).toHaveLength(1);
  });

  it('allows a rename after retirement even with promotion configured', async () => {
    const { click, type } = await render({
      permissions: ['fleet:view', 'cadence:edit'], cadences: () => [{ ...EVENING, retired: true }],
    });
    await click('gardening-cadence-panel-edit');
    await type('gardening-cadence-edit-name', 'Evening sweep');
    await click('gardening-cadence-edit-save');
    expect(stub.forRoute('/api/cadences/cad_evening', 'PATCH')).toHaveLength(1);
  });

  it('offers editing and retirement but cannot turn on promotion with cadence:edit alone', async () => {
    const { q, click } = await render({ permissions: ['fleet:view', 'cadence:edit'] });
    expect(q('gardening-cadence-panel-edit')).not.toBeNull();
    expect(q('gardening-cadence-panel-retire')).not.toBeNull();
    await click('gardening-cadence-chore-edit-odd');
    expect(q('gardening-chore-edit-odd-note')).not.toBeNull();
    expect(q('gardening-chore-edit-odd-promote')).toBeNull();
  });

  it.each([true, false])('checks promotion before re-enabling with cadence:edit alone (promote=%s)', async (promote) => {
    const { q } = await render({
      permissions: ['fleet:view', 'cadence:edit'],
      cadences: () => [{ ...EVENING, retired: true, chores: [gardenChoreView({ promote })] }],
    });
    expect(q('gardening-cadence-panel-edit')).not.toBeNull();
    expect(q('gardening-cadence-panel-enable') !== null).toBe(!promote);
  });

  it('offers promotion with chunk control', async () => {
    const { q, click } = await render();
    await click('gardening-cadence-chore-edit-odd');
    expect(q('gardening-chore-edit-odd-promote')).not.toBeNull();
  });

  it('shows the current actor without a chooser when run_as_editable is false', async () => {
    const { el, click } = await render({ projectId: 'project_acme', runAsEditable: false });
    expect(el.textContent).toContain('Runs as: Builder');
    await click('gardening-cadence-panel-edit');
    expect(el.querySelector('app-run-as fleet-kit-select')).toBeNull();
    expect(stub.forRoute('/api/run-as-choices', 'GET')).toHaveLength(0);
  });

  it('saves the chosen actor against the cadence revision without changing its rhythm', async () => {
    const { fixture, click } = await render({ projectId: 'project_acme' });
    await click('gardening-cadence-panel-edit');
    const controls = fixture.debugElement.queryAll(By.directive(RunAs)).map(node => node.injector.get(RunAs));
    const editor = controls.find(control => control.editable())!;
    expect(editor.projectId()).toBe('project_acme');
    expect(editor.graph()).toEqual(['review', 'gardening']);
    editor.chosen.emit({ kind: 'person' });
    await click('gardening-cadence-edit-save');
    const [call] = stub.forRoute('/api/cadences/cad_evening', 'PATCH');
    expect(call.headers['if-match']).toBe('7');
    expect(call.body).toEqual({ run_as: { kind: 'person' } });
  });

  it('withholds Edit without cadence:edit, even with graph:edit', async () => {
    const { q } = await render({ permissions: ['fleet:view', 'graph:edit'] });
    expect(q('gardening-cadence-panel')).not.toBeNull();
    expect(q('gardening-cadence-panel-edit')).toBeNull();
  });

  it('forwards an errands read failure without hiding cadence controls', async () => {
    const { q } = await render({ errands: () => stubError(500, { detail: 'failed' }) });
    expect(q('gardening-cadence-errands-error-nightly')).not.toBeNull();
    expect(q('gardening-cadence-errands-error-odd')).not.toBeNull();
    expect(q('gardening-cadence-chore-edit-nightly')).not.toBeNull();
    expect(q('gardening-cadence-panel-edit')).not.toBeNull();
  });

  it('shows empty only for chores without matching errands', async () => {
    const { q } = await render({ errands: () => [gardenCadenceErrandView({ chore: 'nightly', scope: 'a' })] });
    expect(q('gardening-cadence-errand-nightly-a')).not.toBeNull();
    expect(q('gardening-cadence-errands-empty-odd')).not.toBeNull();
  });

  it('removes a chore by sending the rest of the whole list against the read revision', async () => {
    const { click } = await render();

    await click('gardening-cadence-chore-remove-nightly');
    await click('confirm-dialog-confirm');

    const [call] = stub.forRoute('/api/cadences/cad_evening', 'PATCH');
    expect(call.headers['if-match']).toBe('7');
    expect(call.body).toEqual({
      chores: [{ key: 'odd', routine: 'docs', scopes: ['web'], mode: 'full', promote: false, note: null, urgency: null }],
    });
  });

  it('renders a stale-revision refusal', async () => {
    const { click, q } = await render({ patch: () => stubError(409, { detail: 'the cadence changed since it was read' }) });

    await click('gardening-cadence-chore-remove-odd');
    await click('confirm-dialog-confirm');

    expect(q('gardening-cadence-panel-error')?.textContent).toContain('the cadence changed since it was read');
  });

  it("shows a refused removal's field message on the panel line", async () => {
    const { click, q } = await render({
      patch: () => stubError(422, { detail: [{ loc: ['body', 'chores', 0, 'routine'], msg: 'no such routine', type: 'value_error' }] }),
    });

    await click('gardening-cadence-chore-remove-nightly');
    await click('confirm-dialog-confirm');

    expect(q('gardening-cadence-panel-error')?.textContent).toContain('no such routine');
  });

  it('names the removal when a refusal carries no message', async () => {
    const { click, q } = await render({ patch: () => stubError(500, {}) });

    await click('gardening-cadence-chore-remove-nightly');
    await click('confirm-dialog-confirm');

    expect(q('gardening-cadence-panel-error')?.textContent).toContain('Remove chore failed.');
  });

  it.each([
    { verb: 'retire', retired: false },
    { verb: 'enable', retired: true },
  ])('sends $verb against the revision captured when the confirmation opened, not the one read at confirm', async ({ verb, retired }) => {
    let read = { ...EVENING, retired };
    const { click, queryClient, fixture } = await render({ cadences: () => [read] });

    await click(`gardening-cadence-panel-${verb}`);
    read = { ...read, revision: 8 };
    await queryClient.invalidateQueries({ queryKey: ['hub', 'cadences'] });
    await settle(fixture, 12);
    await click('confirm-dialog-confirm');

    const [call] = stub.forRoute(`/api/cadences/cad_evening/${verb}`, 'POST');
    expect(call.headers['if-match']).toBe('7');
  });

  it('sends nothing when another cadence is selected under an open confirmation', async () => {
    const { click, fixture } = await render({ cadences: () => [EVENING, MORNING] });

    await click('gardening-cadence-panel-retire');
    await TestBed.inject(Router).navigateByUrl('/gardening/cadences/morning');
    await settle(fixture, 12);
    await click('confirm-dialog-confirm');

    expect(stub.forRoute('/api/cadences/cad_evening/retire', 'POST')).toHaveLength(0);
    expect(stub.forRoute('/api/cadences/cad_morning/retire', 'POST')).toHaveLength(0);
  });

  describe('the cadence edit', () => {
    let read: typeof EVENING;
    const cadences = () => [read];
    beforeEach(() => (read = EVENING));

    it('saves only what changed against the revision it started from, after a refresh moved the read', async () => {
      const { click, type, q, queryClient, fixture } = await render({ cadences });

      await click('gardening-cadence-panel-edit');
      await type('gardening-cadence-edit-name', 'Evening sweep');
      read = { ...EVENING, revision: 8 };
      await queryClient.invalidateQueries({ queryKey: ['hub', 'cadences'] });
      await settle(fixture, 12);
      expect((q('gardening-cadence-edit-name') as HTMLInputElement).value).toBe('Evening sweep');

      await click('gardening-cadence-edit-save');

      const calls = stub.forRoute('/api/cadences/cad_evening', 'PATCH');
      expect(calls).toHaveLength(1);
      expect(calls[0].headers['if-match']).toBe('7');
      expect(calls[0].body).toEqual({ name: 'Evening sweep' });
      expect(q('gardening-cadence-edit')).toBeNull();
    });

    it('keeps the form and the typed draft on a revision conflict, sending once, and restarts from a fresh read', async () => {
      let conflict = true;
      const { click, type, q } = await render({
        cadences,
        patch: () =>
          conflict
            ? stubError(409, { type: 'urn:blizzard:problem:revision-conflict', detail: 'the cadence changed since it was read' })
            : EVENING,
      });

      await click('gardening-cadence-panel-edit');
      await type('gardening-cadence-edit-cron', '0 21 * * *');
      read = { ...EVENING, revision: 8 };
      await click('gardening-cadence-edit-save');

      expect(stub.forRoute('/api/cadences/cad_evening', 'PATCH')).toHaveLength(1);
      expect(q('gardening-cadence-edit-line')?.textContent).toContain('the cadence changed since it was read');
      expect((q('gardening-cadence-edit-cron') as HTMLInputElement).value).toBe('0 21 * * *');
      expect(q('gardening-cadence-panel-error')?.textContent ?? '').not.toContain('changed since');

      conflict = false;
      await click('gardening-cadence-edit-cancel');
      expect(q('gardening-cadence-edit')).toBeNull();
      await click('gardening-cadence-panel-edit');
      expect((q('gardening-cadence-edit-cron') as HTMLInputElement).value).toBe('0 20 * * *');
      await type('gardening-cadence-edit-cron', '0 21 * * *');
      await click('gardening-cadence-edit-save');

      const calls = stub.forRoute('/api/cadences/cad_evening', 'PATCH');
      expect(calls).toHaveLength(2);
      expect(calls[1].headers['if-match']).toBe('8');
      expect(calls[1].body).toEqual({ schedule: { cron: '0 21 * * *', zone: 'America/Chicago' } });
      expect(q('gardening-cadence-edit')).toBeNull();
    });

    it('sends a refused edit again unchanged, and reopens it with no old refusal', async () => {
      const { click, type, q, fixture } = await render({
        cadences,
        patch: () => stubError(409, { detail: 'edit refused' }),
      });

      await click('gardening-cadence-panel-edit');
      await type('gardening-cadence-edit-name', 'Evening sweep');
      await click('gardening-cadence-edit-save');
      expect(q('gardening-cadence-edit-line')?.textContent).toContain('edit refused');
      await click('gardening-cadence-edit-save');
      expect(stub.forRoute('/api/cadences/cad_evening', 'PATCH')).toHaveLength(2);
      expect(q('gardening-cadence-edit-line')?.textContent).toContain('edit refused');

      await click('gardening-cadence-edit-cancel');
      await click('gardening-cadence-panel-edit');
      q('gardening-cadence-edit-name')!.dispatchEvent(new Event('blur'));
      await settle(fixture, 12);
      expect(q('gardening-cadence-edit-line')).toBeNull();
    });

    it('ignores Escape while the save is in flight, so its refusal shows in the dialog still open', async () => {
      const { patch, release } = heldConflict();
      const { click, type, q, fixture } = await render({ cadences, patch });

      await click('gardening-cadence-panel-edit');
      await type('gardening-cadence-edit-cron', '0 21 * * *');
      q('gardening-cadence-edit-save')!.click();
      fixture.detectChanges();
      escape(q('gardening-cadence-edit-dialog')!);
      fixture.detectChanges();
      expect(q('gardening-cadence-edit-dialog')).not.toBeNull();

      release();
      await settle(fixture, 12);
      expect(q('gardening-cadence-edit-line')?.textContent).toContain('the cadence changed since it was read');
      expect((q('gardening-cadence-edit-cron') as HTMLInputElement).value).toBe('0 21 * * *');
    });

    it('keeps a late refusal of the previous cadence\'s save off the edit opened on the next cadence', async () => {
      const { patch, release } = heldConflict();
      const { click, type, q, fixture } = await render({ cadences: () => [read, MORNING], patch });

      await click('gardening-cadence-panel-edit');
      await type('gardening-cadence-edit-cron', '0 21 * * *');
      q('gardening-cadence-edit-save')!.click();
      await pump(fixture);
      await TestBed.inject(Router).navigateByUrl('/gardening/cadences/morning');
      await pump(fixture);
      q('gardening-cadence-panel-edit')!.click();
      await pump(fixture);
      q('gardening-cadence-edit-name')!.dispatchEvent(new Event('blur'));

      release();
      await settle(fixture, 12);
      expect(q('gardening-cadence-edit-dialog')).not.toBeNull();
      expect(q('gardening-cadence-edit-line')).toBeNull();
    });

    it('offers the zones with their offsets as of opening the edit', async () => {
      let now = Date.UTC(2026, 0, 15, 12);
      TestBed.overrideProvider(FLEET_CLOCK, { useValue: () => now });
      const { click, type } = await render();

      now = Date.UTC(2026, 6, 15, 12);
      await click('gardening-cadence-panel-edit');
      await type('gardening-cadence-edit-zone', 'America/Chicago');

      const row = [...document.body.querySelectorAll<HTMLElement>('[role="option"]')].find(
        (r) => r.querySelector('.label')?.textContent?.trim() === 'America/Chicago',
      );
      expect(row?.querySelector('.meta')?.textContent?.trim()).toBe('GMT-5');
    });

    it('refuses an invalid edit inline, sending nothing', async () => {
      const { fixture, click, type, q } = await render();

      await click('gardening-cadence-panel-edit');
      await type('gardening-cadence-edit-zone', 'None');
      [...document.body.querySelectorAll<HTMLElement>('[role="option"]')]
        .find((r) => r.querySelector('.label')?.textContent?.trim() === 'None')!
        .click();
      await fixture.whenStable();
      await click('gardening-cadence-edit-save');

      expect(stub.forRoute('/api/cadences/cad_evening', 'PATCH')).toHaveLength(0);
      expect(q('gardening-cadence-edit-zone')!.closest('fleet-kit-field')!.textContent).toContain(
        'A schedule needs both a cron and a zone',
      );
    });

    it('ends when a chore form opens', async () => {
      const { click, q } = await render();

      await click('gardening-cadence-panel-edit');
      await click('gardening-cadence-chore-edit-odd');

      expect(q('gardening-cadence-edit')).toBeNull();
      expect(q('gardening-chore-edit-dialog-odd')).not.toBeNull();
    });
  });

  describe('the chore forms', () => {
    let read: typeof EVENING;
    const cadences = () => [read];
    beforeEach(() => (read = EVENING));

    it('refuses a blank routine on its field, sending nothing, and focuses it', async () => {
      const { click, type, q } = await render();

      await click('gardening-cadence-chore-edit-odd');
      await type('gardening-chore-edit-odd-routine', '');
      await click('gardening-chore-edit-odd-save');

      expect(stub.forRoute('/api/cadences/cad_evening', 'PATCH')).toHaveLength(0);
      expect(q('gardening-chore-edit-odd-routine')!.closest('fleet-kit-field')!.textContent).toContain('required');
      expect(document.activeElement).toBe(q('gardening-chore-edit-odd-routine'));
    });

    it('edits a chore in place against the revision it opened on, and closes on success', async () => {
      const { click, q, fixture, queryClient } = await render({ cadences });

      await click('gardening-cadence-chore-edit-odd');
      read = { ...EVENING, revision: 9 };
      await queryClient.invalidateQueries({ queryKey: ['hub', 'cadences'] });
      await settle(fixture, 12);
      await click('gardening-chore-edit-odd-scopes-all');
      await click('gardening-chore-edit-odd-save');

      const [call] = stub.forRoute('/api/cadences/cad_evening', 'PATCH');
      expect(call.headers['if-match']).toBe('7');
      const chores = (call.body as { chores: { key: string; scopes: unknown }[] }).chores;
      expect(chores.map((c) => [c.key, c.scopes])).toEqual([
        ['nightly', 'all'],
        ['odd', 'all'],
      ]);
      expect(q('gardening-chore-edit-odd')).toBeNull();
    });

    it("offers the chore routine's linked scopes, then a chosen one it no longer links", async () => {
      const { click, q } = await render({
        cadences: () => [
          { ...EVENING, chores: [gardenChoreView({ chore_id: 'chr_2', key: 'odd', routine: 'docs', scopes: ['old'] })] },
        ],
      });

      await click('gardening-cadence-chore-edit-odd');

      const offered = [...q('gardening-chore-edit-odd')!.querySelectorAll('[data-testid^="gardening-chore-edit-odd-scope-"]')];
      expect(offered.map((e) => e.getAttribute('data-testid'))).toEqual([
        'gardening-chore-edit-odd-scope-api',
        'gardening-chore-edit-odd-scope-web',
        'gardening-chore-edit-odd-scope-old',
      ]);
      expect((q('gardening-chore-edit-odd-scope-old') as HTMLInputElement).checked).toBe(true);
      expect(stub.forRoute('/api/routines/rtn_docs/scopes', 'GET')).toHaveLength(1);
    });

    it("says the routine's scopes are unavailable when their read fails, not that none is linked", async () => {
      const { click, q } = await render({
        cadences: () => [
          { ...EVENING, chores: [gardenChoreView({ chore_id: 'chr_2', key: 'odd', routine: 'docs', scopes: ['old'] })] },
        ],
        routineScopes: () => stubError(500, { title: 'boom', status: 500 }),
      });

      await click('gardening-cadence-chore-edit-odd');

      expect(q('gardening-chore-edit-odd-scopes-error')).not.toBeNull();
      expect(q('gardening-chore-edit-odd-scopes-empty')).toBeNull();
    });

    it('refuses chosen scopes with none checked, sending nothing', async () => {
      const { click, q } = await render();

      await click('gardening-cadence-chore-edit-odd');
      await click('gardening-chore-edit-odd-scope-web');
      await click('gardening-chore-edit-odd-save');

      expect(stub.forRoute('/api/cadences/cad_evening', 'PATCH')).toHaveLength(0);
      expect(q('gardening-chore-edit-odd')!.textContent).toContain('choose at least one scope');
    });

    it('ignores Escape while a chore save is in flight, so its refusal shows in the dialog still open', async () => {
      const { patch, release } = heldConflict();
      const { click, type, q, fixture } = await render({ patch });

      await click('gardening-cadence-chore-edit-odd');
      await type('gardening-chore-edit-odd-note', 'typed');
      q('gardening-chore-edit-odd-save')!.click();
      fixture.detectChanges();
      escape(q('gardening-chore-edit-dialog-odd')!);
      fixture.detectChanges();
      expect(q('gardening-chore-edit-dialog-odd')).not.toBeNull();

      release();
      await settle(fixture, 12);
      expect(q('gardening-chore-edit-odd-line')?.textContent).toContain('the cadence changed since it was read');
      expect((q('gardening-chore-edit-odd-note') as HTMLInputElement).value).toBe('typed');
    });

    it('keeps a late refusal of the previous cadence\'s chore save off the chore edit opened on the next cadence', async () => {
      const { patch, release } = heldConflict();
      const { click, type, q, fixture } = await render({ cadences: () => [EVENING, MORNING], patch });

      await click('gardening-cadence-chore-edit-odd');
      await type('gardening-chore-edit-odd-note', 'typed');
      q('gardening-chore-edit-odd-save')!.click();
      await pump(fixture);
      await TestBed.inject(Router).navigateByUrl('/gardening/cadences/morning');
      await pump(fixture);
      q('gardening-cadence-chore-edit-odd')!.click();
      await pump(fixture);
      q('gardening-chore-edit-odd-note')!.dispatchEvent(new Event('blur'));

      release();
      await settle(fixture, 12);
      expect(q('gardening-chore-edit-dialog-odd')).not.toBeNull();
      expect(q('gardening-chore-edit-odd-line')).toBeNull();
    });

    it('keeps an edit open with its draft on a raced save, sending once, and Cancel restarts from the read', async () => {
      const { click, type, q } = await render({
        patch: () => stubError(409, { type: 'urn:blizzard:problem:revision-conflict', detail: 'the cadence changed since it was read' }),
      });

      await click('gardening-cadence-chore-edit-odd');
      await type('gardening-chore-edit-odd-note', 'typed');
      await click('gardening-chore-edit-odd-save');

      expect(stub.forRoute('/api/cadences/cad_evening', 'PATCH')).toHaveLength(1);
      expect(q('gardening-chore-edit-odd-line')?.textContent).toContain('the cadence changed since it was read');
      expect((q('gardening-chore-edit-odd-note') as HTMLInputElement).value).toBe('typed');

      await click('gardening-chore-edit-odd-cancel');
      expect(q('gardening-chore-edit-odd')).toBeNull();
      await click('gardening-cadence-chore-edit-odd');
      expect((q('gardening-chore-edit-odd-note') as HTMLInputElement).value).toBe('');
    });

    it('sends a refused chore edit again unchanged, and reopens it with no old refusal', async () => {
      const { click, type, q, fixture } = await render({
        patch: () => stubError(409, { detail: 'chore refused' }),
      });

      await click('gardening-cadence-chore-edit-odd');
      await type('gardening-chore-edit-odd-note', 'typed');
      await click('gardening-chore-edit-odd-save');
      expect(q('gardening-chore-edit-odd-line')?.textContent).toContain('chore refused');
      await click('gardening-chore-edit-odd-save');
      expect(stub.forRoute('/api/cadences/cad_evening', 'PATCH')).toHaveLength(2);
      expect(q('gardening-chore-edit-odd-line')?.textContent).toContain('chore refused');

      await click('gardening-chore-edit-odd-cancel');
      await click('gardening-cadence-chore-edit-odd');
      q('gardening-chore-edit-odd-note')!.dispatchEvent(new Event('blur'));
      await settle(fixture, 12);
      expect(q('gardening-chore-edit-odd-line')).toBeNull();
    });

    it("lands a hub refusal of the edited chore's routine on its field", async () => {
      const { click, q } = await render({
        patch: () => stubError(422, { detail: [{ loc: ['body', 'chores', 1, 'routine'], msg: 'unknown routine', type: 'value_error' }] }),
      });

      await click('gardening-cadence-chore-edit-odd');
      await click('gardening-chore-edit-odd-save');

      expect(q('gardening-chore-edit-odd-routine')!.closest('fleet-kit-field')!.textContent).toContain('unknown routine');
      expect(q('gardening-chore-edit-odd')).not.toBeNull();
    });

    it('is open one at a time with the cadence edit and the remove confirm', async () => {
      const { click, q } = await render();

      await click('gardening-cadence-chore-edit-odd');
      await click('gardening-cadence-panel-edit');
      expect(q('gardening-chore-edit-odd')).toBeNull();
      expect(q('gardening-cadence-edit')).not.toBeNull();

      await click('gardening-cadence-chore-edit-nightly');
      expect(q('gardening-cadence-edit')).toBeNull();
      await click('gardening-cadence-chore-remove-odd');
      expect(q('gardening-chore-edit-nightly')).toBeNull();
      expect(q('confirm-dialog')).not.toBeNull();
    });

    it('answers a raced remove on the panel line, from the captured revision', async () => {
      const { click, q } = await render({ patch: () => stubError(409, { detail: 'the cadence changed since it was read' }) });

      await click('gardening-cadence-chore-remove-odd');
      await click('confirm-dialog-confirm');

      expect(q('gardening-cadence-panel-error')?.textContent).toContain('the cadence changed since it was read');
      expect(stub.forRoute('/api/cadences/cad_evening', 'PATCH')).toHaveLength(1);
    });
  });
});

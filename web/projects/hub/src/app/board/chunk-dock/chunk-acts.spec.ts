import { provideZonelessChangeDetection } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';
import { provideTanStackQuery, QueryClient } from '@tanstack/angular-query-experimental';
import { domainChunkDetail, OPERATOR_ME_RESPONSE, settle, stubHubClient } from 'fleet/testing';
import { hubChunkKey } from '../../core/query-keys';
import { ChunkPeopleSection } from '../chunk/chunk-people-section';
import { ChunkDetail } from './chunk-detail';
import { PEOPLE_DETAIL } from './chunk-detail.test-data.translate';

describe.each(['dock', 'general'])('Acts in %s', surface => {
  it.each([true, false])('keeps recorded key attribution and session history with access-keys=%s', async enabled => {
    const id = PEOPLE_DETAIL.chunk_id;
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const common = {
      at: '2026-07-13T12:00:00Z', kind: 'chunk.resume', person: { name: 'Alice', user_id: 'alice' },
      verb: null, subject: { id, kind: 'chunk', name: id },
    };
    const stub = stubHubClient({
      'GET /api/flags': () => ({ flags: { 'access-keys': enabled }, overridden: [] }),
      'GET /api/me': () => OPERATOR_ME_RESPONSE,
      'GET /api/chunks/{chunk_id}': () => PEOPLE_DETAIL,
      'GET /api/chunks/{chunk_id}/work-items': () => ({ items: [] }),
      'GET /api/chunks/{chunk_id}/acts': () => ({
        entries: [
          { ...common, act_id: '2', identity: { identity_id: 'i_1', name: 'grok-bot' }, via: 'key', via_name: 'nightly', key_id: 'key_1', wake_id: null, conversation_id: null, call_id: null, turn_seq: null },
          { ...common, act_id: '1', identity: null, via: 'session', via_name: null, key_id: null, wake_id: null, conversation_id: null, call_id: null, turn_seq: null },
        ],
        next_cursor: null,
      }),
    });
    try {
      TestBed.configureTestingModule({ providers: [provideZonelessChangeDetection(), provideRouter([]), provideTanStackQuery(client)] });
      const fixture = surface === 'dock' ? TestBed.createComponent(ChunkDetail) : TestBed.createComponent(ChunkPeopleSection);
      if (surface === 'dock') fixture.componentRef.setInput('chunkId', id);
      else fixture.componentRef.setInput('detail', domainChunkDetail({ chunk_id: id }));
      await settle(fixture);
      const root = fixture.nativeElement as HTMLElement;
      expect(root.querySelectorAll('app-chunk-people')).toHaveLength(1);
      expect(root.textContent).toContain('Alice as grok-bot via key nightly · chunk.resume');
      expect(root.textContent).toContain('Alice · chunk.resume');
    } finally {
      stub.restore();
    }
  });

  it('protects a live refresh from pagination and announces a later page failure', async () => {
    const id = PEOPLE_DETAIL.chunk_id;
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    let refreshing = false;
    let release!: () => void;
    const held = new Promise<void>(resolve => { release = resolve; });
    let olderReads = 0;
    const stub = stubHubClient({
      'GET /api/me': () => OPERATOR_ME_RESPONSE,
      'GET /api/chunks/{chunk_id}': () => PEOPLE_DETAIL,
      'GET /api/chunks/{chunk_id}/work-items': () => ({ items: [] }),
      'GET /api/chunks/{chunk_id}/acts': async ({ search }) => {
        if (search) {
          olderReads++;
          throw new Error('Older page unavailable');
        }
        if (refreshing) await held;
        return {
          entries: [{
            act_id: refreshing ? '2' : '1', at: '2026-07-13T12:00:00Z', kind: refreshing ? 'chunk.pause' : 'chunk.resume',
            person: { name: refreshing ? 'Sam' : 'Morgan', user_id: refreshing ? 'sam' : 'morgan' },
            identity: null, via: 'session', via_name: null, key_id: null, wake_id: null, conversation_id: null, call_id: null, turn_seq: null, verb: null, subject: { id, kind: 'chunk', name: id },
          }],
          next_cursor: 'older',
        };
      },
    });
    try {
      TestBed.configureTestingModule({ providers: [provideZonelessChangeDetection(), provideRouter([]), provideTanStackQuery(client)] });
      const fixture = surface === 'dock' ? TestBed.createComponent(ChunkDetail) : TestBed.createComponent(ChunkPeopleSection);
      if (surface === 'dock') fixture.componentRef.setInput('chunkId', id);
      else fixture.componentRef.setInput('detail', domainChunkDetail({ chunk_id: id }));
      await settle(fixture);
      const people = (fixture.nativeElement as HTMLElement).querySelector('app-chunk-people')!;
      expect(people.textContent).toContain('Morgan · chunk.resume');
      refreshing = true;
      const refresh = client.invalidateQueries({ queryKey: hubChunkKey(id) });
      const button = () => people.querySelector<HTMLButtonElement>('button')!;
      await expect.poll(() => { fixture.detectChanges(); return button().disabled; }).toBe(true);
      button().click();
      release();
      await refresh;
      await settle(fixture);
      expect(olderReads).toBe(0);
      expect(people.textContent).toContain('Sam · chunk.pause');
      button().click();
      await settle(fixture);
      expect(people.querySelector('[role="alert"]')?.textContent).toContain('Could not load acts');
      expect(people.textContent).toContain('Sam · chunk.pause');
    } finally {
      release();
      stub.restore();
    }
  });
});

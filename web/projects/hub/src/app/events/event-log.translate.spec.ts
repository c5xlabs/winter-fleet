import { eventView } from 'fleet/testing';
import { describe, expect, it } from 'vitest';

import { eventSeverity, fromActorViews, fromEventView, toEventLogSeverity } from './event-log.translate';

describe('eventSeverity', () => {
  it('reads each known severity as itself', () => {
    expect(['info', 'warning', 'critical'].map(eventSeverity)).toEqual(['info', 'warning', 'critical']);
  });

  it('keeps an unforeseen severity raw', () => {
    expect(eventSeverity('emergency')).toEqual({ kind: 'unknown', raw: 'emergency' });
  });
});

describe('toEventLogSeverity', () => {
  it('writes each listed severity as the query param spells it', () => {
    expect((['info', 'warning', 'critical'] as const).map(toEventLogSeverity)).toEqual(['info', 'warning', 'critical']);
  });
});

describe('fromActorViews', () => {
  it('marks a sentinel as one', () => {
    expect(fromActorViews([{ actor: 'sentinel:sen_1', kind: 'sentinel', name: 'gardener' }])).toEqual([
      { value: 'sentinel:sen_1', label: 'Sentinel gardener' },
    ]);
  });

  it('marks a key as one, and tells keys that share a name apart', () => {
    const key = (id: string, name: string) => ({ actor: `key:${id}`, kind: 'key', name });
    expect(fromActorViews([
      { actor: 'agents', kind: 'agent', name: 'Agents' },
      { actor: 'identity:aid_1', kind: 'identity', name: 'nightly' },
      key('key_01AAAA', 'nightly'), key('key_01BBBB', 'nightly'), key('key_01CCCC', 'deploy'),
    ])).toEqual([
      { value: 'agents', label: 'Agents' },
      { value: 'identity:aid_1', label: 'nightly' },
      { value: 'key:key_01AAAA', label: 'Key nightly (AAAA)' },
      { value: 'key:key_01BBBB', label: 'Key nightly (BBBB)' },
      { value: 'key:key_01CCCC', label: 'Key deploy' },
    ]);
  });
});

describe('fromEventView', () => {
  it('keeps the agent, identity, work and person distinct', () => {
    const row = fromEventView(eventView({
      kind: 'act', chunk_id: 'ch_1',
      act: {
        act_id: 'act_1', key_id: null, wake_id: null, conversation_id: null, call_id: null, turn_seq: null, at: '2026-07-16T00:00:00Z', kind: 'chunk.pause', verb: null,
        via: 'agent', via_name: 'Scout', identity: { identity_id: 'aid_1', name: 'Reviewer' },
        person: { user_id: 'u_1', name: 'Alex' }, subject: { kind: 'chunk', id: 'ch_1', name: 'Release notes' },
      },
    }));
    expect(row.act).toEqual({
      agent: 'Scout', identity: 'Reviewer', person: 'Alex', action: 'chunk.pause', subject: 'Release notes',
    });
  });

  it('carries every field as served', () => {
    const wire = eventView({
      id: -3, recorded_at: '2026-07-16T00:00:00Z', severity: 'critical', kind: 'needs-human', message: 'stuck',
      runner_id: 'rn_1', runner_name: 'alpha', chunk_id: 'ch_1', lease_id: 'ls_1', node_name: 'review',
      detail: { reason: 'timeout' },
    });
    expect(fromEventView(wire)).toEqual({
      id: -3, recordedAt: '2026-07-16T00:00:00Z', severity: 'critical', kind: 'needs-human', message: 'stuck',
      runnerId: 'rn_1', runnerName: 'alpha', chunkId: 'ch_1', leaseId: 'ls_1', nodeName: 'review',
      detail: { reason: 'timeout' },
    });
  });

  it('keeps the nullable fields null', () => {
    const entry = fromEventView(eventView({ runner_id: null, chunk_id: null, detail: null }));
    expect([entry.runnerId, entry.runnerName, entry.chunkId, entry.leaseId, entry.nodeName, entry.detail])
      .toEqual([null, null, null, null, null, null]);
  });

  it('keeps an unforeseen severity raw', () => {
    expect(fromEventView(eventView({ severity: 'emergency' as never })).severity)
      .toEqual({ kind: 'unknown', raw: 'emergency' });
  });
});

import type { hubApi } from 'fleet/hub-api';
import type { ChunkAct } from './chunk-acts.domain';

export function toChunkAct(act: hubApi.ActView): ChunkAct {
  return {
    id: act.act_id,
    at: act.at,
    kind: act.kind,
    person: act.person?.name,
    identity: act.identity?.name,
    via: act.via === 'session' ? null : [act.via, act.via_name].filter(Boolean).join(' '),
  };
}

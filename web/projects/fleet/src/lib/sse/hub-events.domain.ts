import type { Open } from '../core/open-vocabulary.domain';

/** Hub stream vocabulary, independent of the generated transport types. */
export const HubEventKind = {
  CHUNK_CHANGED: 'chunk-changed', QUESTION_ASKED: 'question-asked', QUESTION_ANSWERED: 'question-answered',
  DECISION_OPENED: 'decision-opened', DECISION_RESOLVED: 'decision-resolved', QUEUE_CHANGED: 'queue-changed',
  RUNNER_CHANGED: 'runner-changed', HOST_CHANGED: 'host-changed', FLOW_CHANGED: 'flow-changed',
  GARDEN_CHANGED: 'garden-changed', EVENT_LOGGED: 'event-logged',
} as const;
export type HubEventKind = typeof HubEventKind[keyof typeof HubEventKind];

/** Known event kinds are distinct from an unforeseen wire name. */
export type HubEventType = Open<HubEventKind>;

/** Every known cause of a chunk change. */
export const HubChunkCauseKind = {
  MINTED: 'minted',
  PROMOTED: 'promoted',
  DEMOTED: 'demoted',
  GROUPED: 'grouped',
  CLAIMED: 'claimed',
  NODE_COMPLETED: 'node-completed',
  MIGRATED: 'migrated',
  DECISION_SUBMITTED: 'decision-submitted',
  DECISION_RESOLVED: 'decision-resolved',
  QUESTION_ASKED: 'question-asked',
  QUESTION_ANSWERED: 'question-answered',
  ESCALATED: 'escalated',
  REQUEUED: 'requeued',
  RESTARTED: 'restarted',
  DETACHED: 'detached',
  RELEASED: 'released',
  PAUSED: 'paused',
  RESUMED: 'resumed',
  STOPPED: 'stopped',
  COMPLETED: 'completed',
  HUB_ADVANCED: 'hub-advanced',
  DELETED: 'deleted',
  EDITED: 'edited',
} as const;
export type HubChunkCauseKind = typeof HubChunkCauseKind[keyof typeof HubChunkCauseKind];

/** A known cause, or an unforeseen one carrying its raw value. */
export type HubChunkCause = Open<HubChunkCauseKind>;

/** Every known kind of runner change. */
export const HubRunnerKind = {
  PAUSED: 'paused',
  RESUMED: 'resumed',
  LOCALLY_PAUSED: 'locally-paused',
  LOCALLY_RESUMED: 'locally-resumed',
  ADDED: 'added',
  REGISTERED: 'registered',
  HEARTBEAT: 'heartbeat',
  EXTERNAL_USAGE: 'external-usage',
  RETIRED: 'retired',
  REINSTATED: 'reinstated',
  TOKEN_REVOKED: 'token-revoked',
} as const;
export type HubRunnerKind = typeof HubRunnerKind[keyof typeof HubRunnerKind];

/** A known runner change kind, or an unforeseen one carrying its raw value. */
export type HubRunnerChangeKind = Open<HubRunnerKind>;

/** Every known kind of gardening write. */
export const HubGardenKind = {
  CADENCE_CREATED: 'cadence-created',
  CADENCE_EDITED: 'cadence-edited',
  CADENCE_RETIRED: 'cadence-retired',
  CADENCE_ENABLED: 'cadence-enabled',
  SCOPE_CREATED: 'scope-created',
  SCOPE_EDITED: 'scope-edited',
  SCOPE_RETIRED: 'scope-retired',
  SCOPE_ENABLED: 'scope-enabled',
  ROUTINE_CREATED: 'routine-created',
  ROUTINE_EDITED: 'routine-edited',
  ROUTINE_RETIRED: 'routine-retired',
  ROUTINE_ENABLED: 'routine-enabled',
  PROPOSAL_FILED: 'proposal-filed',
  PROPOSAL_EDITED: 'proposal-edited',
  PROPOSAL_PASSED: 'proposal-passed',
  PROPOSAL_ACCEPTED: 'proposal-accepted',
} as const;
export type HubGardenKind = typeof HubGardenKind[keyof typeof HubGardenKind];

/** A known gardening write kind, or an unforeseen one carrying its raw value. */
export type HubGardenChangeKind = Open<HubGardenKind>;

/** One event's payload; a field is absent where its source did not send it. */
export interface HubEventData {
  /** Original payload of an unfamiliar frame, retained for diagnostics. */
  readonly raw?: unknown;
  readonly key?: string | null;
  readonly chunk_id?: string | null;
  readonly runner_id?: string | null;
  readonly runner_name?: string | null;
  readonly host_id?: string | null;
  readonly host_name?: string | null;
  readonly question_id?: string | null;
  readonly decision_id?: string | null;
  readonly flow_id?: string | null;
  readonly submission_id?: string | null;
  /** The gardening record a garden-changed fact names. */
  readonly subject_id?: string | null;
  readonly project_id?: string | null;
  readonly graph_id?: string | null;
  readonly status?: string | null;
  readonly prev_status?: string | null;
  readonly node?: string | null;
  readonly prev_node?: string | null;
  readonly transition_from?: string | null;
  readonly transition_to?: string | null;
  readonly cause?: HubChunkCause | null;
  /** A runner-changed fact's kind. */
  readonly runner_kind?: HubRunnerChangeKind | null;
  /** A garden-changed fact's kind. */
  readonly garden_kind?: HubGardenChangeKind | null;
  /** The open `kind` of other facts; never set on a runner-changed or garden-changed one. */
  readonly kind?: string | null;
  readonly by?: string | null;
  readonly reason?: string | null;
  readonly severity?: string | null;
  readonly outcome?: string | null;
  readonly terminal?: boolean;
}

/** A durable activity row and a live frame share this payload contract. */
export interface ActivityFact {
  readonly type: HubEventType;
  readonly data: HubEventData;
  readonly key?: string;
  readonly at: number;
}

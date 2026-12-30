import type { GraphView } from 'fleet/hub-api';
import type { RunAsCurrent, RunAsSelection } from '../run-as.domain';

export function runAsOption(view: RunAsCurrent) {
  const { kind, identity } = view;
  const request: RunAsSelection | null = kind === 'identity' && identity
    ? { kind, identity_id: identity.identity_id }
    : kind === 'builder' || kind === 'person' ? { kind } : null;
  return {
    value: identity ? `identity:${identity.identity_id}` : kind,
    label: identity ? `Identity: ${identity.name}` : kind === 'builder' ? 'Builder' : kind === 'person' ? 'Person' : kind,
    request,
    disabled: !request,
  };
}

export function previewGraph(graph: GraphView) {
  return {
    steps: graph.nodes.filter(node => node.acts_on_hub).map(node => `${graph.name} / ${node.name}`),
    targets: graph.edges.flatMap(edge => edge.target_graph ? [edge.target_graph] : []),
  };
}

// Limit the Hub change to the Events feed and actor directory; other operations have existing client contracts.
export function hubResponseUnionInput(spec) {
  keyProblemUnionInput(spec);
  responseUnionInput({ paths: { events: spec.paths['/api/events'], actors: spec.paths['/api/events/actors'] } });
}

// openapi-ts selects one media type per status. Combine the declared schemas
// in its input so a generated error includes every actual response variant.
export function keyProblemUnionInput(spec) {
  for (const methods of Object.values(spec.paths)) {
    for (const operation of Object.values(methods)) {
      for (const { content } of Object.values(operation.responses ?? {})) {
        const ordinary = content?.['application/problem+json'];
        const keyed = content?.['application/problem+json; profile="urn:blizzard:access-key"'];
        if (ordinary && keyed) {
          ordinary.schema = { anyOf: [
            ...(keyed.schema.anyOf ?? [keyed.schema]),
            ...(ordinary.schema.anyOf ?? [ordinary.schema]),
          ] };
        }
      }
    }
  }
}

export function responseUnionInput(spec) {
  for (const methods of Object.values(spec.paths)) {
    for (const operation of Object.values(methods)) {
      for (const response of Object.values(operation.responses ?? {})) {
        const content = response.content;
        const json = content?.['application/json'];
        const problem = content?.['application/problem+json'];
        if (json?.schema && problem?.schema) {
          json.schema = { anyOf: [json.schema, problem.schema] };
        }
      }
    }
  }
}

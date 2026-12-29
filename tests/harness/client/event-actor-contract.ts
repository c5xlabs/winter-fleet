import type { HttpValidationError, ListEventActorsApiEventsActorsGetErrors, UnknownProjectProblem } from './wire/hub/types.gen';

// Both JSON media types returned by the actor directory must survive generation.
type Actor422<T extends ListEventActorsApiEventsActorsGetErrors[422]> = T;
export type ActorDirectoryErrors = Actor422<HttpValidationError | UnknownProjectProblem>;

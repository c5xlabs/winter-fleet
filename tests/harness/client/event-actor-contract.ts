import type {
  HttpValidationError,
  InvalidActorSelectorProblem,
  ListEventActorsApiEventsActorsGetErrors,
  ListEventsApiEventsGetErrors,
  MalformedCursorProblem,
  UnknownProjectProblem,
} from './wire/hub/types.gen';

// Both JSON media types returned by the actor directory must survive generation.
type Actor422<T extends ListEventActorsApiEventsActorsGetErrors[422]> = T;
export type ActorDirectoryErrors = Actor422<HttpValidationError | UnknownProjectProblem>;

type Events422<T extends ListEventsApiEventsGetErrors[422]> = T;
export type EventFeedErrors = Events422<HttpValidationError | MalformedCursorProblem | InvalidActorSelectorProblem>;

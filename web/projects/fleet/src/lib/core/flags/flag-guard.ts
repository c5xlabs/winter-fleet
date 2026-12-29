import { inject } from '@angular/core';
import { type CanActivateFn, RedirectCommand } from '@angular/router';

import { AppScope } from '../app-scope';
import { FlagStore } from './flag-store';

/**
 * Keeps a route unreachable by URL while flag `name` is off: waits for the flags read to settle, then lets the
 * navigation through when the flag is on, else redirects to the app's root as {@link AppScope.link} names it, so the
 * redirect keeps whatever scope the app holds. A failed read counts as off.
 */
export function flagGuard(name: string): CanActivateFn {
  return async () => {
    const flags = inject(FlagStore);
    const scope = inject(AppScope);
    // The query can resolve before its reactive observer publishes the answer on a cold link.
    const answer = await flags.whenSettled();
    if (answer.flags?.[name] === true) return true;
    return new RedirectCommand(scope.link('/'), { replaceUrl: true });
  };
}

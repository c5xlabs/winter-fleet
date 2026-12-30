import { type Signal, signal } from '@angular/core';

/** How long the "Copied" state stays up after a copy lands. */
const COPIED_FLASH_MS = 1500;

/** A copy action and the transient "Copied" state it drives. */
export interface CopyFlash {
  /** `true` for a moment after a copy lands. */
  readonly copied: Signal<boolean>;
  readonly failed: Signal<boolean>;
  /** Write `text` to the clipboard, reporting refusal or unavailability. */
  copy(text: string): void;
}

/** One copy button's clipboard behaviour. */
export function createCopyFlash(): CopyFlash {
  const copied = signal(false);
  const failed = signal(false);
  return {
    copied: copied.asReadonly(),
    failed: failed.asReadonly(),
    async copy(text: string): Promise<void> {
      copied.set(false);
      failed.set(false);
      try {
        const clipboard = globalThis.navigator?.clipboard;
        if (!clipboard) {
          failed.set(true);
          return;
        }
        await clipboard.writeText(text);
        copied.set(true);
        setTimeout(() => copied.set(false), COPIED_FLASH_MS);
      } catch {
        failed.set(true);
      }
    },
  };
}

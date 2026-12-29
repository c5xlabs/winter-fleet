import { ChangeDetectionStrategy, Component, input, output, signal } from '@angular/core';
import { KitButton, KitErrorLine } from 'fleet/kit';
import { KitDialog } from 'fleet/kit/dialog';
import { KitSelect } from 'fleet/kit/select';
import type { MemberWork } from './members.domain';
import type { Choice, revokePrompt } from './members-page.model';

@Component({
  selector: 'app-member-removal',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [KitButton, KitDialog, KitErrorLine, KitSelect],
  templateUrl: './member-removal.html',
  styleUrl: './member-removal.css',
})
export class MemberRemoval {
  readonly prompt = input.required<NonNullable<ReturnType<typeof revokePrompt>>>();
  readonly work = input<MemberWork>();
  readonly failed = input(false);
  readonly recipients = input.required<readonly Choice[]>();
  readonly confirmed = output<string>();
  readonly cancelled = output<void>();
  protected readonly handTo = signal('');
}

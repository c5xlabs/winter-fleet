import { ChangeDetectionStrategy, Component, input, output } from '@angular/core';
import { formatAbsolute } from 'fleet/core';
import { KitBadge, KitButton, KitDividedItem, KitDividedList } from 'fleet/kit';
import { keyChoiceLabel, keyStatus, type KeyView } from './keys.domain';

@Component({
  selector: 'app-key-list',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [KitBadge, KitButton, KitDividedItem, KitDividedList],
  templateUrl: './key-list.html',
  styleUrl: './key-list.css',
})
export class KeyList {
  readonly keys = input.required<readonly KeyView[]>();
  readonly tenant = input(false);
  readonly busy = input(false);
  readonly revoke = output<KeyView>();
  readonly replace = output<KeyView>();
  protected readonly status = keyStatus;
  protected readonly label = keyChoiceLabel;
  protected readonly absolute = formatAbsolute;
}

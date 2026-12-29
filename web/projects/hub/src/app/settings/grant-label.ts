import { ChangeDetectionStrategy, Component, input } from '@angular/core';

/** The same role and area describe a person's grant and an automation identity's grant. */
@Component({
  selector: 'app-grant-label',
  changeDetection: ChangeDetectionStrategy.OnPush,
  templateUrl: './grant-label.html',
  styleUrl: './grant-label.css',
})
export class GrantLabel {
  readonly role = input.required<string>();
  readonly area = input.required<string>();
}

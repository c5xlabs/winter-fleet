import { ChangeDetectionStrategy, Component } from '@angular/core';
import { injectNavAccess } from '../../core/auth/nav-access';
import { KeyManagement } from './key-management';

@Component({
  selector: 'app-keys-page',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [KeyManagement],
  templateUrl: './keys.page.html',
  styleUrl: './keys.page.css',
})
export class KeysPage {
  protected readonly access = injectNavAccess();
}

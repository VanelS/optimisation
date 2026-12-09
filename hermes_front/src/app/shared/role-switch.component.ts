import { ChangeDetectionStrategy, Component, inject } from '@angular/core';
import { TranslatePipe } from '@ngx-translate/core';
import { AuthService } from '../services/auth.service';
import { ViewModeService } from '../services/view-mode.service';

@Component({
  selector: 'app-role-switch',
  imports: [TranslatePipe],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `@if (auth.canSwitchView()) {
    <div class="segmented" role="group" [attr.aria-label]="'TOPBAR.VIEW_MODE' | translate">
      <button type="button" [class.active]="view.mode() === 'controller'" [attr.aria-pressed]="view.mode() === 'controller'" (click)="view.setMode('controller')">
        {{ 'ROLES.CONTROLLER' | translate }}
      </button>
      <button type="button" [class.active]="view.mode() === 'manager'" [attr.aria-pressed]="view.mode() === 'manager'" (click)="view.setMode('manager')">
        {{ 'ROLES.MANAGER' | translate }}
      </button>
    </div>
  }`,
})
export class RoleSwitchComponent {
  protected readonly auth = inject(AuthService);
  protected readonly view = inject(ViewModeService);
}

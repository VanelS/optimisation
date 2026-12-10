import { ChangeDetectionStrategy, Component, inject } from '@angular/core';
import { RouterOutlet } from '@angular/router';
import { TranslatePipe } from '@ngx-translate/core';
import { SessionCoordinator } from './services/session-coordinator';
import { SessionLockOverlayComponent } from './shared/session-lock-overlay/session-lock-overlay.component';
import { ToastComponent } from './shared/toast.component';

@Component({
  selector: 'app-root',
  imports: [RouterOutlet, ToastComponent, SessionLockOverlayComponent, TranslatePipe],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <a class="skip-link" href="#main" (click)="skip($event)">{{ 'COMMON.SKIP_TO_CONTENT' | translate }}</a>
    @if (!session.hidesContent()) {
      <router-outlet />
    }
    <div id="toast" appToast></div>
    <app-session-lock-overlay />
  `,
  styles: `
    .skip-link {
      position: absolute;
      left: -9999px;
      top: 8px;
      z-index: 2000;
      padding: 8px 12px;
      border-radius: 8px;
      background: var(--ink);
      color: #fff;
    }
    .skip-link:focus {
      left: 8px;
    }
  `,
})
export class AppComponent {
  protected readonly session = inject(SessionCoordinator);
  constructor() {
    this.session.start();
  }

  // href="#main" resolves against <base href="/"> and would reload the app on /.
  protected skip(event: Event): void {
    event.preventDefault();
    document.getElementById('main')?.focus();
  }
}
